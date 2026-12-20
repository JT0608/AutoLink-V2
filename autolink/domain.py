import re
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .config import Mode
from .reliability import empty_coverage


class TripError(Exception):
    """仅承载可公开的错误消息，禁止传递原始 HTTP 异常。"""


class Place(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=180)
    location: str
    category: str = Field(default="", exclude=True)

    @field_validator("location")
    @classmethod
    def coordinates(cls, value):
        if not re.fullmatch(r"-?\d{1,3}(?:\.\d{1,6})?,-?\d{1,2}(?:\.\d{1,6})?", value):
            raise ValueError("坐标格式错误")
        x, y = map(float, value.split(","))
        if abs(x) > 180 or abs(y) > 90:
            raise ValueError("坐标越界")
        return value


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Trip(Args):
    destination: str = Field(
        min_length=1, max_length=80, description="使用用户原文中的地点，回家填家"
    )
    stop: Literal["none", "fast_charge", "charge"]
    max_extra_minutes: int | None = Field(
        None, ge=0, le=720, description="未指定绕行上限时为空"
    )


class Search(Args):
    area: Literal["midpoint", "origin", "destination"]


class Clarify(Args):
    reason: Literal["destination", "scope", "limit"]


class Option(BaseModel):
    id: str
    name: str
    drive_seconds: int
    extra_seconds: int
    feasible: bool


class Result(BaseModel):
    mode: Mode
    status: Literal[
        "direct",
        "recommended",
        "no_candidates",
        "no_feasible",
        "partial",
        "clarify",
        "unavailable",
    ] = "unavailable"
    message: str = ""
    queried_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    origin: Place | None = None
    destination: Place | None = None
    trip: Trip | None = None
    direct_seconds: int | None = None
    options: list[Option] = Field(default_factory=list)
    best_id: str | None = None
    model_calls: int = 0
    map_calls: int = 0
    cache_hits: int = 0
    filtered_stations: int = 0
    route_batch_ms: list[int] = Field(default_factory=list)
    trace: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    coverage: dict = Field(default_factory=empty_coverage)
    calls: list[dict] = Field(default_factory=list)


def compare(place: Place, seconds: int, direct: int, limit: int | None) -> Option:
    extra = max(0, seconds - direct)
    return Option(
        id=place.id,
        name=place.name,
        drive_seconds=seconds,
        extra_seconds=extra,
        feasible=limit is None or extra <= limit * 60,
    )
