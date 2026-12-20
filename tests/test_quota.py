import asyncio

import httpx
import pytest


def test_smoke_budget_and_repeat_guard(tmp_path):
    from autolink.smoke_budget import MapBudget

    async def run():
        file = tmp_path / "used.txt"
        sent = []

        def respond(request):
            sent.append(request.url.host)
            return httpx.Response(200)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond),
            event_hooks={"request": [MapBudget(file)]},
        ) as client:
            await client.post("https://api.deepseek.com/chat/completions")
            assert not file.exists()
            url = "https://restapi.amap.com/v3/direction/driving?key=secret"
            results = await asyncio.gather(
                *(client.get(url) for _ in range(10)), return_exceptions=True
            )
            assert sum(isinstance(x, httpx.RequestError) for x in results) == 3
            assert sent.count("restapi.amap.com") == 7
            assert file.read_text().splitlines() == ["attempt"] * 7
            client.event_hooks["request"] = [MapBudget(file)]
            with pytest.raises(httpx.RequestError):
                await client.get(url)
            assert len(sent) == 8

    asyncio.run(run())
