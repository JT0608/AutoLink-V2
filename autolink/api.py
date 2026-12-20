import json
import os
from contextlib import asynccontextmanager
from pathlib import Path as FilePath
from sqlite3 import Error as SQLiteError
from typing import Annotated

from fastapi import FastAPI, Path
from fastapi import Request as HTTPRequest
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.background import BackgroundTask

from .agent import plan
from .amap import PlaceCache
from .config import load_settings
from .domain import Result
from .http_trace import RequestTrace, quiet_urls, request_id
from .network import make_client
from .replay import CASES
from .sessions import Message, session_service
from .smoke_budget import MapBudget


@asynccontextmanager
async def lifespan(app):
    quiet_urls()
    config = load_settings()
    async with make_client(config) as client:
        if config.mode == "live" and os.getenv("AUTOLINK_PHASE35_SMOKE") == "1":
            ledger = (
                FilePath(__file__).resolve().parents[1]
                / "reports"
                / "phase35_amap_attempts.txt"
            )
            client.event_hooks["request"].append(MapBudget(ledger))
        app.state.client = client
        app.state.config = config
        app.state.cache = PlaceCache(ttl=config.poi_ttl)
        async with session_service(config, client, app.state.cache) as sessions:
            app.state.sessions = sessions
            yield


app = FastAPI(title="AutoLink V2", version="0.5.4", lifespan=lifespan)
app.add_middleware(RequestTrace)


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    return JSONResponse(
        {"detail": "请求参数或会话版本格式错误", "request_id": request_id.get()}, 422
    )


@app.get("/ready")
async def ready(http: HTTPRequest):
    state = http.app.state
    try:
        if state.config.mode == "live":
            state.config.check()
        await state.sessions.saver.conn.execute_fetchall(
            "SELECT 1 FROM saved_trips LIMIT 1"
        )
    except (ValueError, SQLiteError):
        return JSONResponse({"ready": False}, 503)
    return {"ready": True}


SessionId = Annotated[str, Path(pattern="^[0-9a-f]{32}$")]


@app.post("/sessions/messages")
async def message(body: Message, http: HTTPRequest):
    return await http.app.state.sessions.send(body)


@app.get("/sessions/{sid}")
async def latest(sid: SessionId, http: HTTPRequest):
    return await http.app.state.sessions.read(sid)


@app.get("/sessions/{sid}/history")
async def history(sid: SessionId, http: HTTPRequest):
    return await http.app.state.sessions.read(sid, "history")


@app.post("/sessions/{sid}/resume")
async def resume(sid: SessionId, http: HTTPRequest):
    return await http.app.state.sessions.read(sid, "resume")


@app.delete("/sessions/{sid}", status_code=204)
async def delete(sid: SessionId, http: HTTPRequest):
    await http.app.state.sessions.read(sid, "delete")


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=500, examples=[CASES["ok"]])


@app.get("/health")
async def health(http: HTTPRequest):
    config = http.app.state.config
    return {
        "mode": config.mode,
        "configured": config.mode == "replay" or not config.missing(),
    }


@app.post("/plan", response_model=Result)
async def create_plan(request: Request, http: HTTPRequest):
    """查询路线。只读，检查 status 后再展示结果。"""
    state = http.app.state
    return await plan(request.text, state.config, state.client, state.cache)


@app.post("/sessions/stream")
async def stream(body: Message, http: HTTPRequest):
    events = http.app.state.sessions.events(body)
    first = await anext(events)

    def frame(name, data):
        return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    async def chunks():
        try:
            yield frame(*first)
            async for event in events:
                yield frame(*event)
        except Exception:  # noqa: BLE001 - never expose upstream exception text over SSE
            http.scope["stream_failed"] = True
            yield frame(
                "error",
                {
                    "request_id": request_id.get(),
                    "message": "规划中断，请从历史会话恢复",
                },
            )
        finally:
            await events.aclose()

    return StreamingResponse(
        chunks(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        background=BackgroundTask(events.aclose),
    )


@app.get("/sessions")
async def catalog(http: HTTPRequest):
    return await http.app.state.sessions.catalog()


@app.get("/trips")
async def trips(http: HTTPRequest):
    return await http.app.state.sessions.catalog(trips=True)


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=1)
    option_id: str = Field(min_length=1, max_length=256)


@app.post("/sessions/{sid}/confirm")
async def confirm(sid: SessionId, body: Confirmation, http: HTTPRequest):
    return await http.app.state.sessions.read(
        sid, "confirm", body.revision, body.option_id
    )


@app.get("/sessions/{sid}/map")
async def geometry(
    sid: SessionId, revision: int, http: HTTPRequest, historical: bool = False
):
    return await http.app.state.sessions.read(
        sid, "historical_map" if historical else "map", revision
    )


dist = FilePath(__file__).resolve().parents[1] / "web" / "dist"
if dist.is_dir():
    app.mount("/", StaticFiles(directory=dist, html=True), name="cockpit")
