from collections.abc import Awaitable, Callable

import httpx2
from prometheus_client.parser import text_string_to_metric_families

from .metrics import Metrics, create_app

TOKEN = "synthetic-scrape"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
type Samples = dict[tuple[str, tuple[tuple[str, str], ...]], float]


def make_client(
    metrics: Metrics, work: Callable[[], Awaitable[None]] | None = None
) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=create_app(metrics, TOKEN, work)),
        base_url="http://test",
    )


async def samples(
    client: httpx2.AsyncClient, *, pool: bool = False, multiprocess: bool = False
) -> Samples:
    response = await client.get("/metrics", headers=AUTH)
    assert response.status_code == 200
    result: Samples = {}
    expected = {
        "http_in_progress": "gauge",
        "worker_attempts": "counter",
        "worker_results": "counter",
        "worker_duration_seconds": "histogram",
    }
    if pool:
        expected["db_connections"] = "gauge"
    if not multiprocess:
        for name in ("worker_attempts", "worker_results", "worker_duration_seconds"):
            expected[f"{name}_created"] = "gauge"
    for family in text_string_to_metric_families(response.text):
        assert expected.pop(family.name) == family.type
        for sample in family.samples:
            key = sample.name, tuple(sorted(sample.labels.items()))
            assert key not in result
            result[key] = sample.value
    assert not expected
    return result
