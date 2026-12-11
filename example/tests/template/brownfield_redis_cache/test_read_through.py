from dataclasses import dataclass, field

import pytest

from .read_through import Hit, JsonValue, Lookup, Unavailable, UnencodableValue, read_through


@dataclass
class Cache:
    result: Lookup
    writes: list[tuple[str, JsonValue]] = field(default_factory=list[tuple[str, JsonValue]])

    async def read(self, key: str) -> Lookup:
        assert key == "report"
        return self.result

    async def fill(self, key: str, value: JsonValue) -> None:
        self.writes.append((key, value))


@pytest.mark.parametrize(
    ("result", "response", "source_reads", "writes"),
    [
        (Hit(None), "None", 0, []),
        (Hit("unencodable"), "fresh", 1, []),
        (Unavailable.MISS, "fresh", 1, [("report", "fresh")]),
        (Unavailable.UNSUPPORTED, "fresh", 1, []),
        (Unavailable.REDIS_ERROR, "fresh", 1, []),
    ],
)
async def test_read_through_preserves_cache_result(
    result: Lookup, response: str, source_reads: int, writes: list[tuple[str, JsonValue]]
) -> None:
    cache = Cache(result)
    reads = 0

    async def load() -> JsonValue:
        nonlocal reads
        reads += 1
        return "fresh"

    def render(value: JsonValue) -> str:
        if value == "unencodable":
            raise UnencodableValue
        return str(value)

    assert await read_through(cache, "report", load, render) == response
    assert reads == source_reads
    assert cache.writes == writes
