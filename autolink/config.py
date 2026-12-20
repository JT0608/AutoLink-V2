import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import BaseModel, Field, SecretStr

Mode = Literal["live", "replay"]


class ConfigurationError(ValueError):
    """配置检查产生的可公开错误消息。"""


class Settings(BaseModel):
    db: Path = Field(
        default_factory=lambda: Path(
            os.getenv("AUTOLINK_DB")
            or Path(__file__).resolve().parents[1] / ".local" / "sessions.sqlite"
        )
    )
    mode: Mode = "replay"
    llm_key: SecretStr = SecretStr("")
    amap_key: SecretStr = SecretStr("")
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    origin: str = "116.480000,39.996000"
    home: str = "116.330000,39.940000"
    network: Literal["system", "direct"] = "system"
    connect_timeout: float = Field(default=5, gt=0, le=30)
    poi_ttl: int = Field(default=60, ge=0, le=600)
    city: str = "北京"

    def missing(self) -> list[str]:
        pairs = {"LLM_API_KEY": self.llm_key, "AMAP_API_KEY": self.amap_key}
        return [k for k, v in pairs.items() if not v.get_secret_value().strip()]

    def check(self):
        url = urlsplit(self.base_url)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.query
            or url.fragment
        ):
            raise ConfigurationError("请检查 LLM_BASE_URL，需使用 HTTPS 服务地址")
        if self.missing():
            raise ConfigurationError("请先配置 " + "、".join(self.missing()))
        for key in (self.llm_key, self.amap_key):
            if not all(33 <= ord(char) <= 126 for char in key.get_secret_value()):
                raise ConfigurationError(
                    "密钥格式异常，请检查多余空格、换行或非英文标点。"
                )


def load_settings(mode: Mode | None = None) -> Settings:
    env = {
        **dotenv_values(
            Path(__file__).resolve().parents[1] / ".env",
            encoding="utf-8-sig",
            interpolate=False,
        ),
        **os.environ,
    }
    fields = {
        "db": "AUTOLINK_DB",
        "llm_key": "LLM_API_KEY",
        "amap_key": "AMAP_API_KEY",
        "base_url": "LLM_BASE_URL",
        "model": "LLM_MODEL",
        "origin": "TRIP_ORIGIN",
        "home": "TRIP_HOME",
        "city": "TRIP_CITY",
        "network": "AUTOLINK_NETWORK",
        "connect_timeout": "AUTOLINK_CONNECT_TIMEOUT",
        "poi_ttl": "AUTOLINK_POI_TTL",
    }
    values = {
        field: env[name].strip() for field, name in fields.items() if env.get(name)
    }
    try:
        return Settings(mode=mode or env.get("AUTOLINK_MODE") or "replay", **values)
    except ValueError:
        raise ConfigurationError("请检查运行模式、网络与配置参数格式") from None
