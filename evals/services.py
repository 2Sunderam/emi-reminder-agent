"""The services the eval harness uses on its own side of the call.

Scenario files point at these functions by name, for example
`factory: evals.services.judge_llm`. Each one receives the config block from
the scenario file and returns a Pipecat service.

The bot under test runs GPT-6 Luna. The simulated borrower and the judge run
the larger GPT-6.1 Terra, so the test side is stronger than the side being tested.
"""

import os
from pathlib import Path

import aiohttp
from dotenv import load_dotenv

from pipecat.services.cartesia.tts import CartesiaHttpTTSService
from pipecat.services.deepgram.stt import DeepgramSegmentedSTTService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transcriptions.language import Language

load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=True)


def borrower_llm(config: dict) -> OpenAILLMService:
    """The LLM that plays the borrower.

    The borrower hangs up by calling a tool, and OpenAI only allows tools on
    this endpoint with reasoning turned off.
    """
    return OpenAILLMService(
        api_key=os.environ["OPENAI_API_KEY"],
        settings=OpenAILLMService.Settings(
            model=config["model"],
            extra={"reasoning_effort": "none"},
        ),
    )


def judge_llm(config: dict) -> OpenAILLMService:
    """The LLM that judges each conversation. It uses no tools, so it can reason."""
    return OpenAILLMService(
        api_key=os.environ["OPENAI_API_KEY"],
        settings=OpenAILLMService.Settings(
            model=config["model"],
            extra={"reasoning_effort": config.get("reasoning_effort", "low")},
        ),
    )


def borrower_voice(config: dict) -> CartesiaHttpTTSService:
    """The borrower's voice in voice-to-voice evals.

    Language is Hindi so the same voice can speak English, Hindi or a mix.
    """
    return CartesiaHttpTTSService(
        api_key=os.environ["CARTESIA_API_KEY"],
        settings=CartesiaHttpTTSService.Settings(
            model="sonic-3.6",
            voice=config["voice"],
            language=Language.HI,
        ),
    )


def bot_transcriber(config: dict) -> DeepgramSegmentedSTTService:
    """Transcribes what the bot said, so the borrower and the judge can read it.

    The multilingual model handles English, Hindi and Hinglish. Formatting is
    off so amounts and dates stay in words, as the bot actually said them.
    """
    return DeepgramSegmentedSTTService(
        api_key=os.environ["DEEPGRAM_API_KEY"],
        # One HTTP request per bot utterance; the session lives as long as the eval run.
        aiohttp_session=aiohttp.ClientSession(),
        settings=DeepgramSegmentedSTTService.Settings(
            model="nova-3",
            language="multi",
            smart_format=False,
            numerals=False,
            punctuate=True,
        ),
    )
