import asyncio

import pytest
from app import main
from mosp import middleware as mosp_middleware


@pytest.mark.parametrize("failure", [None, "bootstrap", "request"])
def test_lifespan_bootstraps_before_serving(monkeypatch, failure):
    order = []

    def bootstrap():
        order.append("bootstrap")
        if failure == "bootstrap":
            raise RuntimeError("bootstrap failed")

    monkeypatch.setattr(mosp_middleware, "bootstrap_initial_admin", bootstrap)

    async def exercise():
        async with main.app.router.lifespan_context(main.app):
            order.append("serve")
            if failure == "request":
                raise RuntimeError("request failed")

    if failure:
        with pytest.raises(RuntimeError, match=f"^{failure} failed$"):
            asyncio.run(exercise())
    else:
        asyncio.run(exercise())
    assert order == (
        ["bootstrap"] if failure == "bootstrap" else ["bootstrap", "serve"]
    )
    assert main.app.router.on_startup == []
    assert main.app.router.on_shutdown == []
