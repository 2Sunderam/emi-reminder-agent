"""Entry point that lets Pipecat's eval harness call the reminder bot.

The eval suite starts this file once per scenario run. Pipecat's development
runner opens a WebSocket, the harness connects to it, and the same pipeline
as a browser call (`run_bot` in bot.py) answers it. Which borrower is being
called comes from the manifest's `runner_body`, for example
`{"borrower_id": "B001"}`.

Run the whole suite from the project root with:

    uv run pipecat eval suite evals/manifest.yaml

Text scenarios only, without spending text-to-speech credits:

    EVAL_TEXT_ONLY=1 uv run pipecat eval suite evals/manifest.yaml -s text

Voice scenarios only:

    uv run pipecat eval suite evals/manifest.yaml -s voice
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# This file lives in evals/, so the project's own modules (bot, database, ...)
# have to be put on the import path before they can be imported.
sys.path.insert(0, str(PROJECT_ROOT))

# Outcome records from eval runs go to their own file, apart from real calls.
os.environ.setdefault("OUTCOMES_FILE", str(PROJECT_ROOT / "evals" / "results" / "call_outcomes.json"))

load_dotenv(PROJECT_ROOT / ".env", override=True)

from pipecat.evals.transport import EvalTransportParams  # noqa: E402
from pipecat.runner.types import RunnerArguments  # noqa: E402
from pipecat.runner.utils import create_transport  # noqa: E402

import database  # noqa: E402
from bot import run_bot  # noqa: E402


async def bot(runner_args: RunnerArguments):
    borrower_id = (runner_args.body or {}).get("borrower_id")
    borrower = database.get_borrower(borrower_id)
    if borrower is None:
        raise ValueError(f"Unknown borrower in runner body: {borrower_id}")

    transport = await create_transport(
        runner_args,
        {"eval": lambda: EvalTransportParams(audio_in_enabled=True, audio_out_enabled=True)},
    )
    # Text-only runs never play the agent's voice, so they skip Cartesia and
    # spend no text-to-speech credits. Voice runs must leave this unset.
    text_only = os.getenv("EVAL_TEXT_ONLY") == "1"
    await run_bot(transport, borrower, speak_aloud=not text_only)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
