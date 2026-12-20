"""One-shot, pre-dispatch quota guard for the Phase 3.5 live browser check."""

import httpx


class MapBudget:
    limit = 7

    def __init__(self, path):
        self.path = path
        self.used = 0

    async def __call__(self, request):
        if request.url.host != "restapi.amap.com":
            return
        if self.used >= self.limit:
            raise httpx.RequestError("高德验收额度已用完", request=request)
        # No await between reservation and increment. Exclusive create also
        # rejects a second process, including after an interrupted test.
        try:
            with self.path.open("a" if self.used else "x", encoding="ascii") as ledger:
                ledger.write("attempt\n")
        except OSError:
            raise httpx.RequestError(
                "验收已执行或无法写入额度记录", request=request
            ) from None
        self.used += 1
