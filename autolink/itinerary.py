"""Compute travel and stop costs without letting the model invent durations."""

import asyncio
from datetime import datetime, timedelta
from time import perf_counter

from .domain import TripError
from .reliability import PARTIAL, record_batch


def orders(pickup, station, order):
    if not pickup or not station:
        return [[p for p in (pickup, station) if p]]
    if order == "pickup_first":
        return [[pickup, station]]
    if order == "charge_first":
        return [[station, pickup]]
    return [[pickup, station], [station, pickup]]


def score(intent, station, via, seconds, direct, depart):
    dwell = ((intent.pickup_minutes or 0) if intent.pickup else 0) + (
        (intent.charge_minutes or 0) if station else 0
    )
    arrival = depart + timedelta(seconds=seconds + 60 * dwell)
    extra = max(0, seconds - direct)
    reasons = []
    if intent.max_extra_minutes is not None and extra > intent.max_extra_minutes * 60:
        reasons.append(f"额外行车超出 {extra - intent.max_extra_minutes * 60} 秒")
    slack = None
    if intent.deadline:
        limit = datetime.combine(
            depart.date(),
            datetime.strptime(intent.deadline, "%H:%M").time(),
            tzinfo=depart.tzinfo,
        )
        slack = int((limit - arrival).total_seconds())
        if slack < 0:
            reasons.append(f"预计迟到 {-slack} 秒")
    return {
        "_via": [p.model_dump() for p in via],
        "id": station.id if station else "route",
        "station": station.name if station else None,
        "stops": [p.name for p in via],
        "drive_seconds": seconds,
        "extra_seconds": extra,
        "dwell_minutes": dwell,
        "arrival": arrival.isoformat(),
        "slack_seconds": slack,
        "feasible": not reasons,
        "conflicts": reasons,
    }


async def evaluate(maps, origin, dest, pickup, stations, intent, r):
    depart = datetime.fromisoformat(r["departure"])
    direct = r["direct_seconds"]
    if not pickup and not stations:
        return [score(intent, None, [], direct, direct, depart)]
    jobs = [
        (s, via)
        for s in (stations or [None])
        for via in orders(pickup, s, intent.order)
    ]
    gate = asyncio.Semaphore(3)

    async def route(via):
        async with gate:
            return await maps.drive(origin, dest, via)

    start = perf_counter()
    durations = await asyncio.gather(
        *(route(via) for _, via in jobs), return_exceptions=True
    )
    r["route_batch_ms"].append(round((perf_counter() - start) * 1000))
    by_station = {}
    record_batch(r["coverage"], [s.id if s else "route" for s, _ in jobs], durations)

    def rank(opt):
        return (
            not opt["feasible"],
            opt["feasible"] and not opt["preferred"],
            opt["drive_seconds"],
            opt["id"],
        )

    for (station, via), value in zip(jobs, durations, strict=True):
        if value is None or isinstance(value, TripError):
            r["warnings"].append(
                " → ".join(p.name for p in via)
                + "："
                + (str(value) if value else "无可用路线")
            )
            continue
        if isinstance(value, BaseException):
            raise value
        opt = score(intent, station, via, value, direct, depart)
        opt["preferred"] = (
            len(via) < 2
            or intent.priority in (None, "fastest")
            or via[0] == (pickup if intent.priority == "pickup" else station)
        )
        prior = by_station.get(opt["id"])
        if prior is None or rank(opt) < rank(prior):
            by_station[opt["id"]] = opt
    if not by_station:
        raise TripError("全部经停路线不可用，请重试。")
    return sorted(by_station.values(), key=rank)


def finish(r):
    options = r["options"]
    selected = r["selected"]
    best = (
        next((o for o in options if o["id"] == selected), None)
        if selected
        else options[0]
    )
    if r["coverage"]["failed"] and not any(o["feasible"] for o in options):
        r.update(status="partial", message=PARTIAL, best_id=None)
    elif not best:
        r.update(status="clarify", message="选中的站点已不在候选中，请重新选择。")
    elif not best["feasible"]:
        others = any(o["feasible"] for o in options)
        reason = "、".join(best["conflicts"])
        r.update(
            status="clarify" if others else "no_feasible",
            message=("指定方案" if selected else "已查最快方案")
            + reason
            + (
                "。另有可行候选，是否换站？"
                if others
                else "。是否调整时间、绕行上限或取消经停？"
            ),
        )
    else:
        stops = best["stops"]
        if not stops:
            r.update(
                options=[],
                direct_route=best,
                status="direct",
                message="直达，预计 "
                + best["arrival"][11:19]
                + " 到达"
                + r["intent"]["destination"]
                + "。",
            )
            return
        r.update(
            status="recommended" if stops else "direct",
            best_id=best["id"],
            message=("经停" + " → ".join(stops) if stops else "直达")
            + "，预计 "
            + best["arrival"][11:19]
            + " 到达"
            + r["intent"]["destination"]
            + "。",
        )
