"""The voice pipeline for a single reminder call.

The same pipeline serves browser calls (see server.py) and eval runs (see
evals/eval_bot.py); only the transport that carries the audio differs.

Audio flows through the pipeline like this:

    browser mic -> Deepgram Flux STT -> OpenAI LLM -> Cartesia TTS -> browser speaker

Flux STT decides when the borrower has finished speaking, and Silero VAD
detects when they start talking over the agent so it can stop (barge-in).
"""

import asyncio
import os

from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMMessagesAppendFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService
from pipecat.services.openai.responses.llm import (
    OpenAIResponsesLLMService,
    OpenAIResponsesReasoningConfig,
)
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import BaseTransport
from pipecat.workers.runner import WorkerRunner

import database
from prompt import build_system_prompt
from tools import ALL_TOOLS, CallSession, build_outcome_record, count_borrower_messages

DEFAULT_LLM_MODEL = "gpt-6-luna"

# Seconds of silence from the borrower before the agent checks they are still there.
SILENCE_TIMEOUT_SECONDS = 8
# How many times the agent checks on a silent borrower before hanging up.
MAX_SILENCE_PROMPTS = 2
# Seconds to wait for the borrower's first "Hello" before the agent greets them.
PICKUP_GREETING_DELAY_SECONDS = 5
# "Esha - Calm Guide", a Cartesia Hindi voice suited to reminder calls.
DEFAULT_CARTESIA_VOICE_ID = "72656902-fb4b-4c31-af52-c3b68e2cae26"


def create_services(borrower: dict):
    stt = DeepgramFluxSTTService(
        api_key=os.environ["DEEPGRAM_API_KEY"],
        settings=DeepgramFluxSTTService.Settings(
            model="flux-general-multi",
            language_hints=[Language.EN, Language.HI],
        ),
    )

    # The Responses API keeps one open connection and only sends what changed
    # since the last turn, which keeps replies fast on a live call.
    llm = OpenAIResponsesLLMService(
        api_key=os.environ["OPENAI_API_KEY"],
        settings=OpenAIResponsesLLMService.Settings(
            model=os.getenv("OPENAI_MODEL", DEFAULT_LLM_MODEL),
            system_instruction=build_system_prompt(borrower),
            # Reasoning adds seconds of silence before each reply, which a phone call can't afford.
            reasoning=OpenAIResponsesReasoningConfig(effort="none"),
        ),
    )

    # Cartesia speaks Hindi and English in one voice, switching mid-sentence.
    # With the language set to Hindi it reads Devanagari, English, or a mix of both.
    tts = CartesiaTTSService(
        api_key=os.environ["CARTESIA_API_KEY"],
        settings=CartesiaTTSService.Settings(
            model="sonic-3.6",
            voice=os.getenv("CARTESIA_VOICE_ID", DEFAULT_CARTESIA_VOICE_ID),
            language=Language.HI,
        ),
    )

    return stt, llm, tts


async def run_bot(transport: BaseTransport, borrower: dict, speak_aloud: bool = True):
    """Run one call. Text-only evals pass speak_aloud=False to skip text-to-speech."""
    logger.info(f"Starting call with {borrower['borrower_id']} ({borrower['name']})")

    session = CallSession(borrower=borrower)

    stt, llm, tts = create_services(borrower)

    context = LLMContext(tools=ALL_TOOLS)
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(),
            user_idle_timeout=SILENCE_TIMEOUT_SECONDS,
        ),
    )

    processors = [transport.input(), stt, user_aggregator, llm]
    if speak_aloud:
        processors.append(tts)
    processors += [transport.output(), assistant_aggregator]
    pipeline = Pipeline(processors)

    worker = PipelineWorker(
        pipeline,
        app_resources=session,
        processor_unusable_policy=ProcessorUnusablePolicy.END,
    )
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    async def instruct_agent(instruction: str):
        """Give the LLM a one-off instruction and let it reply in its own words."""
        await worker.queue_frame(
            LLMMessagesAppendFrame(
                messages=[{"role": "developer", "content": instruction}], run_llm=True
            )
        )

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(aggregator, strategy, message):
        session.silence_prompts = 0
        logger.info(f"Borrower said: {message.content}")

    # Pipecat starts this timer each time the agent finishes speaking, and
    # fires it once if the borrower stays silent for SILENCE_TIMEOUT_SECONDS.
    @user_aggregator.event_handler("on_user_turn_idle")
    async def on_user_turn_idle(aggregator):
        session.silence_prompts += 1
        logger.info(f"Borrower silent, prompt {session.silence_prompts}")
        if session.silence_prompts <= MAX_SILENCE_PROMPTS:
            await instruct_agent(
                "The borrower has gone silent. Briefly check that they are still "
                "there, in the language you are using now."
            )
        else:
            session.borrower_unresponsive = True
            await instruct_agent(
                "The borrower is still silent. Call end_call with outcome no_response "
                "and a goodbye saying you will try again later."
            )

    # The idle timer only starts after the agent has spoken. Since the borrower
    # speaks first, a borrower who picks up and says nothing needs this one.
    async def greet_if_borrower_stays_silent():
        await asyncio.sleep(PICKUP_GREETING_DELAY_SECONDS)
        if count_borrower_messages(context) == 0:
            logger.info("Borrower silent after pickup, greeting first")
            await instruct_agent(
                "The call has connected but the person has not spoken yet. Greet them, "
                "introduce yourself, ask if you are speaking with the borrower, then "
                "wait for their answer. Do not end the call."
            )

    pickup_greeting_task: asyncio.Task | None = None

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        nonlocal pickup_greeting_task
        pickup_greeting_task = asyncio.create_task(greet_if_borrower_stays_silent())

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        if pickup_greeting_task:
            pickup_greeting_task.cancel()
        if not session.outcome_recorded:
            record = build_outcome_record(
                session,
                outcome="call_disconnected",
                notes="The call ended before the agent recorded an outcome.",
            )
            database.save_outcome(record)
            logger.info(f"Call disconnected early, recorded: {record}")
        await runner.cancel()

    await runner.run()
