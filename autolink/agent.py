import asyncio
import re
from contextlib import AsyncExitStack
from time import perf_counter

import httpx
from pydantic import ValidationError

from .amap import AMap
from .config import ConfigurationError, Settings
from .constraints import inconsistent_limit, scope_message
from .domain import Place, Result, TripError, compare
from .model import Model
from .reliability import PARTIAL, record_batch
from .replay import Recording


async def plan(
    text: str, config: Settings, client: httpx.AsyncClient, cache=None
) -> Result:
    result = Result(mode=config.mode)
    try:
        async with AsyncExitStack() as stack:
            if config.mode == "live":
                config.check()
                model = Model(config, client, result, text)
            else:
                model = Recording(text)
                cache = None
                client = await stack.enter_async_context(
                    httpx.AsyncClient(transport=httpx.MockTransport(model.respond))
                )
                config = Settings()
            maps = AMap(config, client, result, cache)
            result.origin = Place(id="origin", name="配置起点", location=config.origin)
            await _run(text, model, maps, config, result)
    except (TripError, ConfigurationError) as exc:
        result.message = str(exc)
    except ValidationError:
        result.message = "起点或家庭坐标无效，请使用经度,纬度。"
    except ValueError:
        result.message = "配置或服务响应格式错误。"
    return result


async def _run(text, model, maps, config, result):
    name, args = await model.next_call(["resolve_trip", "clarify"])
    result.trace.append(name)
    if name == "clarify":
        result.status = "clarify"
        result.message = {
            "destination": "您要去哪里？请提供明确地点，再查顺路的站。",
            "scope": scope_message(text),
            "limit": "请说明最多接受多少分钟的额外行车时间。",
        }[args.reason]
        return
    result.trip = args
    if args.destination not in text:
        result.status = "clarify"
        result.message = "未能核对原文中的目的地，请提供完整地点名。"
        return
    # 仅用于发现显式语义冲突，不从关键词生成计划。
    denied = re.search(
        r"(?:不需要|不用|不要|别|无需|取消)(?:去|找)?(?:快充|充电|超充)", text
    )
    fast = re.search(r"(?:找|去|顺路|需要)(?:一?个|一?家)?(?:快充|超充)", text)
    if (denied and args.stop != "none") or (
        not denied and fast and args.stop != "fast_charge"
    ):
        result.status = "clarify"
        result.message = "未能确认充电需求，请说明是直达、普通充电还是快充。"
        return
    if inconsistent_limit(text, args.max_extra_minutes):
        result.status = "clarify"
        result.message = "绕行上限与原文不一致，请重新描述。"
        return
    if args.destination == "家":
        destination = Place(id="home", name="家（配置坐标）", location=config.home)
    else:
        matches = await maps.resolve(args.destination)
        if len(matches) != 1:
            result.status = "clarify"
            result.message = (
                "未找到匹配地点，请补充名称或检查城市。"
                if not matches
                else "存在多个匹配地点，请补充更具体的地点名。"
            )
            return
        destination = matches[0]
    origin = result.origin
    result.destination = destination
    direct = await maps.drive(origin, destination)
    if direct is None:
        raise TripError("没有可用的直达路线，无法计算绕行。")
    result.direct_seconds = direct
    if args.stop == "none":
        result.status = "direct"
        result.message = "已查询直达路线。"
        return

    result.warnings.append(
        "仅比较行车耗时，不含充电与排队时间。站点功率、营业状态和空位未核实。"
    )
    if args.stop == "fast_charge":
        result.warnings.append("仅按站名筛选可能的快充站。")
    model.observe(direct_seconds=direct, stop=args.stop)
    midpoint = ",".join(
        f"{(float(a) + float(b)) / 2:.6f}"
        for a, b in zip(origin.location.split(","), destination.location.split(","))
    )
    centers = {
        "midpoint": midpoint,
        "origin": origin.location,
        "destination": destination.location,
    }
    seen = set()
    searched = set()
    for _ in range(2):
        name, search = await model.next_call(["compare_stations"])
        if search.area in searched:
            break
        searched.add(search.area)
        result.trace.append(f"{name}({search.area})")
        places = [
            p
            for p in await maps.nearby(centers[search.area], args.stop)
            if p.id not in seen
        ]
        seen.update(p.id for p in places)
        started = perf_counter()
        durations = await asyncio.gather(
            *(maps.drive(origin, destination, p) for p in places),
            return_exceptions=True,
        )
        result.route_batch_ms.append(round((perf_counter() - started) * 1000))
        errors = []
        record_batch(result.coverage, [p.id for p in places], durations)
        for place, seconds in zip(places, durations, strict=True):
            if isinstance(seconds, TripError):
                errors.append(seconds)
                result.warnings.append(f"{place.id} 路线查询失败。{seconds}")
                continue
            if isinstance(seconds, BaseException):
                raise seconds
            if seconds is None:
                result.warnings.append(f"{place.id} 没有可用的经停路线。")
                continue
            result.options.append(
                compare(place, seconds, direct, args.max_extra_minutes)
            )
        if result.options:
            break
        if errors:
            raise errors[0]
        model.observe(no_routes=True, searched=sorted(searched))
    if not result.options:
        if seen:
            raise TripError("找到候选站，但无法取得经停时间。")
        result.status = "no_candidates"
        result.message = "已查区域没有匹配的候选，可改用普通充电站或调整区域。"
        return
    result.options.sort(key=lambda x: (x.drive_seconds, x.id))
    best = result.options[0]
    if best.feasible:
        result.status = "recommended"
        result.best_id = best.id
        result.message = f"已查候选中建议经停{best.name}。"
    elif result.coverage["failed"]:
        result.status = "partial"
        result.message = PARTIAL
    else:
        result.status = "no_feasible"
        result.message = "已查路线均超过绕行上限，是否放宽限制？"
