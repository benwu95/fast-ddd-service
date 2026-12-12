import asyncio
import os
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from prometheus_client import multiprocess

from .metrics import Metrics, Worker
from .support import AUTH, make_client, samples


async def _serve() -> None:
    metrics = Metrics()
    worker = Worker(metrics)
    entered, release = asyncio.Event(), asyncio.Event()

    async def hold() -> None:
        entered.set()
        await release.wait()
        worker.process(1, lambda: None)

    async with make_client(metrics, hold) as client, asyncio.TaskGroup() as tasks:
        request = tasks.create_task(client.post("/work", headers=AUTH))
        await entered.wait()
        print("ready", flush=True)
        while True:
            command = await asyncio.to_thread(input)
            if command == "stop":
                return
            if command == "finish":
                release.set()
                assert (await request).status_code == 204
            values = await samples(client, multiprocess=True)
            active = values["http_in_progress", ()]
            attempts = values["worker_attempts_total", ()]
            print(active, attempts, flush=True)


@asynccontextmanager
async def _child(directory: Path) -> AsyncGenerator[asyncio.subprocess.Process]:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "brownfield_prometheus.test_multiprocess",
        cwd=Path(__file__).parents[1],
        env={**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(directory)},
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        assert process.stdout
        assert await process.stdout.readline() == b"ready\n"
        yield process
        assert process.stdin
        process.stdin.write(b"stop\n")
        assert await process.wait() == 0
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
        multiprocess.mark_process_dead(  # pyright: ignore[reportUnknownMemberType]
            process.pid, path=str(directory)
        )


async def _check(
    process: asyncio.subprocess.Process, command: str, expected: tuple[int, int]
) -> None:
    assert process.stdin
    assert process.stdout
    process.stdin.write(f"{command}\n".encode())
    assert tuple(map(float, (await process.stdout.readline()).split())) == expected


async def test_two_processes(tmp_path: Path) -> None:
    async with asyncio.timeout(45):
        for generation in ("first", "restart"):
            directory = tmp_path / generation
            directory.mkdir()
            async with _child(directory) as first:
                async with _child(directory) as second:
                    assert len(list(directory.glob("gauge_livesum_*.db"))) == 2
                    for child in (first, second):
                        await _check(child, "scrape", (2, 0))
                    await _check(first, "finish", (1, 1))
                    await _check(second, "finish", (0, 2))
                    await _check(first, "scrape", (0, 2))
                assert len(list(directory.glob("gauge_livesum_*.db"))) == 1
                await _check(first, "scrape", (0, 2))
            assert not list(directory.glob("gauge_livesum_*.db"))
            assert len(list(directory.glob("counter_*.db"))) == 2


if __name__ == "__main__":
    asyncio.run(_serve())
