"""LangGraph checkpoints store plain data only. Clients and keys stay in memory."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from time import perf_counter
from typing import Literal, TypedDict
from uuid import uuid4

import httpx
from fastapi import HTTPException
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from pydantic import Field, ValidationError, model_validator

from . import execution
from .amap import AMap
from .config import ConfigurationError, Settings
from .domain import Args, Place, Result, TripError
from .itinerary import evaluate, finish
from .policy import normalize
from .reliability import empty_coverage
from .revision import Intent, apply_edit, parse_edit
from .session_replay import RECEIPTS, parse_sample, transport

SHANGHAI = timezone(timedelta(hours=8))


class Message(Args):
    text: str = Field(min_length=1, max_length=500)
    session_id: str | None = Field(None, pattern="^[0-9a-f]{32}$")
    revision: int | None = Field(None, ge=1)
    event: Literal["normal", "traffic", "clear", "timeout", "partial"] = "normal"

    @model_validator(mode="after")
    def check_version(self):
        if (self.session_id is None) != (self.revision is None):
            raise ValueError("继续会话需要 session_id 与 revision")
        return self


class State(TypedDict, total=False):
    request: dict
    answer: dict
    geo: dict
    area: int


def next_step(state):
    return END if state["answer"]["status"] != "planning" else "locate"


def after_search(state):
    if state["answer"]["status"] != "planning":
        return END
    return (
        "search" if state["area"] == 1 and not state["geo"]["stations"] else "calculate"
    )


def make_graph(service, saver):
    graph = StateGraph(State)
    graph.add_node("interpret", service.interpret)
    graph.add_node("locate", execution.observed(service.locate))
    graph.add_node("search", execution.observed(service.search))
    graph.add_node("calculate", service.calculate)
    graph.add_edge(START, "interpret")
    graph.add_conditional_edges("interpret", next_step, ["locate", END])
    graph.add_conditional_edges(
        "locate",
        lambda s: (
            END
            if s["answer"]["status"] != "planning"
            else (
                "search"
                if s["answer"]["intent"]["stop"] in ("charge", "fast_charge")
                else "calculate"
            )
        ),
        ["calculate", "search", END],
    )
    graph.add_conditional_edges("search", after_search, ["calculate", "search", END])
    graph.add_edge("calculate", END)
    return graph.compile(checkpointer=saver)


class Sessions:
    def __init__(self, config, client, cache, saver):
        self.config = config if config.mode == "live" else Settings()
        self.client = client
        self.cache = cache
        self.saver = saver
        self.graph = make_graph(self, saver)
        self.locks = [asyncio.Lock() for _ in range(64)]

    def key(self, sid):
        return {"configurable": {"thread_id": self.config.mode + "-" + sid}}

    def lock(self, sid):
        return self.locks[int(sid[:4], 16) % len(self.locks)]

    async def send(self, msg):
        async for kind, data in self.events(msg):
            if kind == "result":
                result = data
        return result

    async def events(self, msg):
        if self.config.mode == "live" and msg.event != "normal":
            raise HTTPException(422, "在线模式不接受仿真事件")
        sid = msg.session_id or uuid4().hex
        key = self.key(sid)
        async with self.lock(sid):
            before = await self.graph.aget_state(key)
            if msg.session_id and not before.values:
                raise HTTPException(404, "会话不存在")
            if before.next:
                raise HTTPException(409, "上轮未完成，请先恢复")
            if msg.revision != before.values.get("answer", {}).get("revision"):
                raise HTTPException(409, "版本已过期，请读取最新方案")
            data = msg.model_dump()
            data["session_id"] = sid
            yield "start", {"session_id": sid}
            start = perf_counter()
            emitted = 0
            async for update in self.graph.astream(
                {"request": data}, key, stream_mode="updates"
            ):
                for node, fields in update.items():
                    answer = fields["answer"]
                    steps = answer.get("execution", {}).get("steps", [])
                    new_steps = steps[emitted:]
                    emitted = len(steps)
                    yield (
                        "progress",
                        {
                            "node": node,
                            "steps": new_steps,
                            "elapsed_ms": round((perf_counter() - start) * 1000),
                            "map_calls": answer["map_calls"],
                            "model_calls": answer["model_calls"],
                        },
                    )
            final = answer
        yield "result", final

    async def read(self, sid, action="get", revision=None, option_id=None):
        key = self.key(sid)
        async with self.lock(sid):
            state = await self.graph.aget_state(key)
            if not state.values:
                raise HTTPException(404, "会话不存在")
            if action == "delete":
                await self.saver.conn.execute(
                    "DELETE FROM saved_trips WHERE thread=?",
                    (key["configurable"]["thread_id"],),
                )
                await self.saver.conn.commit()
                await self.saver.adelete_thread(key["configurable"]["thread_id"])
                return None
            if action == "historical_map":
                async for snapshot in self.graph.aget_state_history(key):
                    if (
                        not snapshot.next
                        and snapshot.values.get("answer", {}).get("revision")
                        == revision
                    ):
                        return snapshot.values.get("geo", {}).get("geometry", {})
                raise HTTPException(404, "该版本不存在")
            if action == "history":
                return [
                    s.values["answer"]
                    async for s in self.graph.aget_state_history(key)
                    if not s.next and "answer" in s.values
                ]
            if state.next:
                if action != "resume":
                    raise HTTPException(409, "上轮未完成，请先恢复")
                return (await self.graph.ainvoke(None, key))["answer"]
            r = state.values["answer"]
            if revision is not None and r["revision"] != revision:
                raise HTTPException(409, "方案已更新，请恢复最新会话")
            if action == "map":
                return state.values.get("geo", {}).get("geometry", {})
            if action == "confirm":
                return await self.save(key["configurable"]["thread_id"], r, option_id)
            return r

    async def save(self, thread, r, option_id):
        route = None
        if r["status"] == "recommended":
            route = next(
                (o for o in r["options"] if o["id"] == option_id == r["best_id"]), None
            )
        elif r["status"] == "direct":
            route = r.get("direct_route")
        if not route or not route["feasible"] or route["id"] != option_id:
            raise HTTPException(409, "只能保存当前推荐或直达方案，请重新规划")
        record = {
            k: r[k] for k in ("session_id", "revision", "mode", "intent", "departure")
        }
        record.update(route=route, saved_at=datetime.now(SHANGHAI).isoformat())
        rows = await self.saver.conn.execute_fetchall(
            """INSERT INTO saved_trips(thread,revision,data) VALUES(?,?,?)
            ON CONFLICT(thread,revision) DO UPDATE SET data=saved_trips.data RETURNING data""",
            (thread, r["revision"], json.dumps(record, ensure_ascii=False)),
        )
        await self.saver.conn.commit()
        return json.loads(rows[0][0])

    async def catalog(self, trips=False):
        query = (
            "SELECT data FROM saved_trips WHERE thread LIKE ? ORDER BY rowid DESC"
            if trips
            else "SELECT thread_id FROM checkpoints WHERE thread_id LIKE ? GROUP BY thread_id ORDER BY MAX(checkpoint_id) DESC"
        )
        rows = await self.saver.conn.execute_fetchall(query, (self.config.mode + "-%",))
        if trips:
            return [json.loads(row[0]) for row in rows]
        items = []
        for (thread,) in rows:
            sid = thread.split("-", 1)[1]
            state = await self.graph.aget_state(self.key(sid))
            if state.values:
                items.append(
                    {
                        "session_id": sid,
                        "text": state.values["request"]["text"],
                        "pending": bool(state.next),
                        "revision": state.values.get("answer", {}).get("revision", 0),
                    }
                )
        return items

    async def interpret(self, state):
        prev = state.get("answer", {})
        req = state["request"]
        text = req["text"]
        live = self.config.mode == "live"
        clock = (
            datetime.now(SHANGHAI).replace(microsecond=0)
            if live
            else datetime(2026, 12, 16, 18, 10, tzinfo=SHANGHAI)
        )
        r = {
            "session_id": req["session_id"],
            "text": text,
            "revision": (req["revision"] or 0) + 1,
            "mode": self.config.mode,
            "status": "planning",
            "message": "",
            "intent": prev.get("intent", Intent().model_dump()),
            "departure": clock.isoformat(),
            "options": [],
            "excluded": prev.get("excluded", []),
            "selected": prev.get("selected"),
            "traffic": {"traffic": True, "clear": False}.get(
                req["event"], prev.get("traffic", False)
            ),
            "best_id": None,
            "direct_seconds": None,
            "trace": ["interpret"],
            "warnings": [],
            "model_calls": 0,
            "map_calls": 0,
            "cache_hits": 0,
            "filtered_stations": 0,
            "route_batch_ms": [],
        }
        run = r["execution"] = execution.start(live)
        usage = Result(mode=self.config.mode)
        t = perf_counter()
        stage = "parse"
        edit = None
        try:
            if live:
                self.config.check()
                edit = await parse_edit(self.client, self.config, usage, text, prev)
            else:
                edit = parse_sample(text)
                if text in RECEIPTS and not prev:
                    source, receipt = RECEIPTS[text]
                    run.update(
                        source=source,
                        usage=receipt["usage"],
                        historical_ms=receipt["ms"],
                    )
            execution.step(run, stage, t, action=edit.action)
            stage = "normalize"
            t = perf_counter()
            run["raw"] = execution.fields(edit.model_dump(exclude_defaults=True))
            normalized = normalize(prev, text, edit)
            execution.record_edit(run, edit, normalized)
            execution.step(run, stage, t, changes=len(run["changes"]))
            stage = "context"
            t = perf_counter()
            intent, excluded, selected = apply_edit(prev, text, normalized)
            r.update(intent=intent.model_dump(), excluded=excluded, selected=selected)
            if edit.action == "cancel":
                r.update(status="cancelled", message="已取消整个规划。")
            elif not intent.destination:
                raise TripError("您要去哪里？已记住本轮经停需求。")
            elif live and intent.pickup == "快递点":
                raise TripError("请补充具体取件点名称。")
            elif intent.deadline and intent.pickup and intent.pickup_minutes is None:
                raise TripError("取件预计停留几分钟？")
            elif (
                intent.deadline
                and intent.stop in ("fast_charge", "charge")
                and intent.charge_minutes is None
            ):
                raise TripError("充电预计停留几分钟？")
        except ConfigurationError as exc:
            r.update(status="unavailable", message=str(exc))
        except TripError as exc:
            r.update(
                status="unavailable" if live and edit is None else "clarify",
                message=str(exc),
            )
        if usage.calls:
            run["usage"] = usage.calls[0].get("usage")
        run["intent"] = execution.fields(r["intent"])
        execution.step(run, stage, t, status=r["status"])
        r["model_calls"] = usage.model_calls
        r["coverage"] = usage.coverage
        r["calls"] = usage.calls
        return {"answer": r, "geo": {}, "area": 0}

    @asynccontextmanager
    async def maps(self, state, r):
        stats = Result(mode=self.config.mode, map_calls=r["map_calls"])
        try:
            if self.config.mode == "live":
                yield AMap(self.config, self.client, stats, self.cache)
            else:
                async with httpx.AsyncClient(
                    transport=transport(state["request"]["event"], r["traffic"])
                ) as client:
                    yield AMap(self.config, client, stats)
        except TripError as exc:
            r.update(status="unavailable", message=str(exc), best_id=None)
        except ValidationError:
            r.update(status="unavailable", message="地点数据或配置坐标格式错误")
        finally:
            r["map_calls"] = stats.map_calls
            r["calls"] = [*r.get("calls", []), *stats.calls]
            r["cache_hits"] += stats.cache_hits
            r["filtered_stations"] += stats.filtered_stations
            r["trace"].extend(stats.trace)

    async def locate(self, state):
        r = state["answer"].copy()
        r["trace"] = [*r["trace"], "resolve_places"]
        i = Intent(**r["intent"])
        geo = {"stations": []}
        async with self.maps(state, r) as maps:
            origin = Place(id="origin", name="起点", location=self.config.origin)
            geo["origin"] = origin.model_dump()
            for key, name in (("destination", i.destination), ("pickup", i.pickup)):
                if not name:
                    continue
                if name == "家":
                    place = Place(id="home", name="家", location=self.config.home)
                else:
                    matches = await maps.resolve(name)
                    if len(matches) != 1:
                        r.update(
                            status="clarify",
                            message=f"无法唯一定位{name}，请补充具体地点名。",
                        )
                        return {"answer": r, "geo": geo}
                    place = matches[0]
                geo[key] = place.model_dump()
            r["trace"].append("direct")
            maps.lines = {}
            direct = await maps.drive(origin, Place(**geo["destination"]))
            geo["direct_line"] = maps.lines.get((), [])
            if direct is None:
                raise TripError("没有可用的直达路线。")
            r["direct_seconds"] = direct
        return {"answer": r, "geo": geo}

    async def search(self, state):
        r = state["answer"].copy()
        geo = state["geo"].copy()
        idx = state["area"]
        start = geo["origin"]["location"]
        end = geo["destination"]["location"]
        center = ",".join(
            f"{(float(x) + float(y)) / 2:.6f}"
            for x, y in zip(start.split(","), end.split(","), strict=True)
        )
        r["trace"] = [
            *r["trace"],
            "search_midpoint" if not idx else "search_destination",
        ]
        async with self.maps(state, r) as maps:
            stations = await maps.nearby(
                end if idx else center, r["intent"]["stop"], r["excluded"]
            )
            geo["stations"] = [p.model_dump() for p in stations]
            if not stations and idx:
                r.update(
                    status="no_candidates",
                    message="已查区域没有匹配站点，是否调整需求？",
                )
        return {"answer": r, "geo": geo, "area": idx + 1}

    async def calculate(self, state):
        started = perf_counter()
        r = state["answer"].copy()
        if r.get("execution"):
            r["execution"] = {**r["execution"], "steps": list(r["execution"]["steps"])}
        geo = state["geo"].copy()
        r["trace"] = [*r["trace"], "route_options", "check_constraints"]
        r["coverage"] = empty_coverage()
        r["warnings"] = ["预计时间不含排队和未指定的停留，未核实充电功率和空位。"]
        r["route_batch_ms"] = []
        async with self.maps(state, r) as maps:
            maps.lines = {}
            r["options"] = await evaluate(
                maps,
                Place(**geo["origin"]),
                Place(**geo["destination"]),
                Place(**geo["pickup"]) if "pickup" in geo else None,
                [Place(**p) for p in geo["stations"]],
                Intent(**r["intent"]),
                r,
            )
            geometry = {}
            for opt in r["options"]:
                via = opt.pop("_via")
                places = [geo["origin"], *via, geo["destination"]]
                geometry[opt["id"]] = {
                    "names": [p["name"] for p in places],
                    "points": [
                        list(map(float, p["location"].split(","))) for p in places
                    ],
                    "line": maps.lines.get(tuple(p["id"] for p in via), [])
                    if via
                    else geo.get("direct_line", []),
                }
            geo["geometry"] = geometry
        if r.get("execution"):
            execution.step(
                r["execution"],
                "calculate",
                started,
                calls=r["map_calls"] - state["answer"]["map_calls"],
                checked=r["coverage"]["total"],
                failed=r["coverage"]["failed"],
                feasible=sum(o["feasible"] for o in r["options"]),
                status=r["status"],
            )
        if r["status"] == "planning":
            decision_start = perf_counter()
            finish(r)
            if r.get("execution"):
                best = next(
                    (o for o in r["options"] if o["id"] == r["best_id"]),
                    r.get("direct_route") or {},
                )
                execution.step(
                    r["execution"],
                    "decision",
                    decision_start,
                    status=r["status"],
                    slack_seconds=best.get("slack_seconds"),
                    extra_seconds=best.get("extra_seconds"),
                )
        return {"answer": r, "geo": geo}


@asynccontextmanager
async def session_service(config, client, cache):
    path = config.db
    path.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
        await saver.setup()
        await saver.conn.execute(
            "CREATE TABLE IF NOT EXISTS saved_trips(thread TEXT, revision INTEGER,data TEXT, PRIMARY KEY(thread,revision))"
        )
        await saver.conn.commit()
        yield Sessions(config, client, cache, saver)
