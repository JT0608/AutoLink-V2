import httpx

from .config import Settings


def make_client(settings: Settings, client_type=httpx.AsyncClient):
    # 异步 HTTPX 通过 AnyIO 交错尝试多个地址，保留证书校验与原始域名。
    return client_type(
        trust_env=settings.network == "system",
        limits=httpx.Limits(
            max_connections=24, max_keepalive_connections=12, keepalive_expiry=60
        ),
    )
