"""FastAPI server: serves the test page and connects browser calls to the bot.

Run with:  uv run server.py
Then open: http://localhost:7860
"""

from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse

from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.request_handler import (
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport

import database
from bot import run_bot

load_dotenv(override=True)

STATIC_DIR = Path(__file__).parent / "static"

webrtc_handler = SmallWebRTCRequestHandler()


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await webrtc_handler.close()


app = FastAPI(lifespan=lifespan)


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/borrowers")
async def list_borrowers():
    """Names and IDs only, for the borrower picker on the test page."""
    return [
        {"borrower_id": borrower["borrower_id"], "name": borrower["name"]}
        for borrower in database.load_borrowers()
    ]


@app.post("/api/offer")
async def offer(request: SmallWebRTCRequest, background_tasks: BackgroundTasks):
    """Start a call: the browser sends its WebRTC offer and gets the bot's answer back."""
    borrower_id = (request.request_data or {}).get("borrower_id")
    borrower = database.get_borrower(borrower_id)
    if borrower is None:
        raise HTTPException(status_code=404, detail=f"Unknown borrower: {borrower_id}")

    async def start_bot(connection: SmallWebRTCConnection):
        transport = SmallWebRTCTransport(
            webrtc_connection=connection,
            params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
        )
        background_tasks.add_task(run_bot, transport, borrower)

    return await webrtc_handler.handle_web_request(
        request=request, webrtc_connection_callback=start_bot
    )


@app.patch("/api/offer")
async def add_ice_candidates(request: SmallWebRTCPatchRequest):
    await webrtc_handler.handle_patch_request(request)
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, host="localhost", port=7860)
