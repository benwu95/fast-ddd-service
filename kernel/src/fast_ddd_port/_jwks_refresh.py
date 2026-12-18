import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

_REFRESH_INTERVAL = 5


@dataclass
class _Flight:
    task: asyncio.Task[None]
    waiters: int = 0


class RefreshCoordinator:
    def __init__(self, max_age: int, clock: Callable[[], float]) -> None:
        self._interval = min(max_age, _REFRESH_INTERVAL)
        self._clock = clock
        self._next_attempt: float | None = None
        self._failed = False
        self._current: _Flight | None = None

    async def refresh(self, download: Callable[[], Awaitable[float]]) -> None:
        flight = self._current
        if flight is not None and flight.task.done():
            self._finish(flight.task)
            flight = None
        if flight is None:
            if self._next_attempt is not None and self._clock() < self._next_attempt:
                if self._failed:
                    raise RuntimeError("JWKS refresh unavailable")
                return
            task = asyncio.eager_task_factory(asyncio.get_running_loop(), self._run(download))
            flight = _Flight(task)
            self._current = flight
            flight.task.add_done_callback(self._finish)
        elif not flight.waiters:
            raise RuntimeError("JWKS refresh shutting down")

        flight.waiters += 1
        try:
            await asyncio.shield(flight.task)
        finally:
            flight.waiters -= 1
            if not flight.waiters and not flight.task.done():
                flight.task.cancel()
                # A second cancellation must not let the client close during cleanup.
                while not flight.task.done():
                    try:
                        await asyncio.wait((flight.task,))
                    except asyncio.CancelledError:
                        continue

    async def _run(self, download: Callable[[], Awaitable[float]]) -> None:
        try:
            # Arm cancellation handling eagerly, but publish the flight before I/O.
            await asyncio.sleep(0)
            fetched_at = await download()
        except BaseException:
            self._failed = True
            self._next_attempt = self._clock() + _REFRESH_INTERVAL
            raise
        self._failed = False
        self._next_attempt = fetched_at + self._interval

    def _finish(self, task: asyncio.Task[None]) -> None:
        if self._current is None or self._current.task is not task:
            return
        self._current = None
        if not task.cancelled():
            task.exception()
