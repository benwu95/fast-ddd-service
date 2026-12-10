import asyncio
import math
import statistics
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Literal

import asyncpg
import sqlalchemy
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.pool import QueuePool

from .diagnostics import SqlDiagnosticsSummary, SqlProbe, has_active_sql_probes

type BenchmarkPhase = Literal["aa", "ab", "control"]
type BenchmarkVariant = Literal["baseline", "candidate", "control"]
type QueryOperation = Callable[[AsyncSession], Awaitable[object]]


@dataclass(frozen=True, slots=True)
class BenchmarkConfig:
    dataset_size: int
    concurrency: int
    warmup_iterations: int
    samples_per_round: int
    rounds: int
    max_regression_ratio: float

    def __post_init__(self) -> None:
        if self.dataset_size < 1:
            raise ValueError(f"dataset_size must be >= 1, got {self.dataset_size}")
        if self.concurrency < 1:
            raise ValueError(f"concurrency must be >= 1, got {self.concurrency}")
        if self.warmup_iterations < 0:
            raise ValueError(f"warmup_iterations must be >= 0, got {self.warmup_iterations}")
        if self.samples_per_round < 1:
            raise ValueError(f"samples_per_round must be >= 1, got {self.samples_per_round}")
        if self.rounds < 2:
            raise ValueError(f"rounds must be >= 2 for order reversal, got {self.rounds}")
        if self.max_regression_ratio <= 0 or math.isnan(self.max_regression_ratio):
            raise ValueError(
                f"max_regression_ratio must be positive, got {self.max_regression_ratio}"
            )


@dataclass(frozen=True, slots=True)
class RoundMetrics:
    round_index: int
    phase: BenchmarkPhase
    execution_order: str
    variant: BenchmarkVariant
    sample_count: int
    error_count: int
    error_rate: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    mean_ms: float
    raw_latencies_ms: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class BenchmarkReport:
    config: BenchmarkConfig
    sdk_version: str
    diagnostics_baseline: SqlDiagnosticsSummary
    diagnostics_candidate: SqlDiagnosticsSummary
    aa_rounds: tuple[RoundMetrics, ...]
    ab_rounds: tuple[RoundMetrics, ...]
    control_rounds: tuple[RoundMetrics, ...]
    threshold_ratio: float
    observed_ratio: float
    regression_detected: bool


def _validate_pool_capacity(engine: AsyncEngine, concurrency: int) -> None:
    pool = engine.pool
    if isinstance(pool, QueuePool):
        # QueuePool._max_overflow may be negative (unlimited); cap only when bounded >= 0.
        overflow = getattr(pool, "_max_overflow", 0)
        if isinstance(overflow, int) and overflow >= 0:
            capacity = pool.size() + overflow
            if concurrency > capacity:
                raise ValueError(
                    f"concurrency ({concurrency}) exceeds engine pool capacity ({capacity})"
                )


def _percentile(sorted_values: Sequence[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (len(sorted_values) - 1) * fraction
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return sorted_values[lower]
    weight = rank - lower
    return sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight


async def _run_probed_diagnostic(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    operation: QueryOperation,
) -> SqlDiagnosticsSummary:
    with SqlProbe(engine) as probe:
        async with session_factory() as session:
            await operation(session)
    if has_active_sql_probes(engine):
        raise RuntimeError("SqlProbe failed to detach after diagnostic sampling")
    return probe.summary


async def _measure_round(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    operation: QueryOperation,
    *,
    round_index: int,
    phase: BenchmarkPhase,
    execution_order: str,
    variant: BenchmarkVariant,
    samples: int,
    concurrency: int,
) -> RoundMetrics:
    if has_active_sql_probes(engine):
        raise RuntimeError("SQL diagnostic probes must not be active during timed benchmark runs")

    semaphore = asyncio.Semaphore(concurrency)
    latencies_ms: list[float] = []
    error_count = 0

    async def execute_one() -> None:
        nonlocal error_count
        async with semaphore:
            started = time.perf_counter()
            try:
                async with session_factory() as session:
                    await operation(session)
            except Exception:
                error_count += 1
            else:
                latencies_ms.append((time.perf_counter() - started) * 1000.0)

    async with asyncio.TaskGroup() as group:
        for _ in range(samples):
            group.create_task(execute_one())

    sorted_latencies = sorted(latencies_ms)
    return RoundMetrics(
        round_index=round_index,
        phase=phase,
        execution_order=execution_order,
        variant=variant,
        sample_count=samples,
        error_count=error_count,
        error_rate=error_count / samples,
        p50_ms=_percentile(sorted_latencies, 0.50),
        p95_ms=_percentile(sorted_latencies, 0.95),
        p99_ms=_percentile(sorted_latencies, 0.99),
        mean_ms=statistics.fmean(sorted_latencies) if sorted_latencies else 0.0,
        raw_latencies_ms=tuple(latencies_ms),
    )


async def run_benchmark(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    config: BenchmarkConfig,
    baseline_op: QueryOperation,
    candidate_op: QueryOperation,
    control_op: QueryOperation,
) -> BenchmarkReport:
    """Run probed SQL diagnostics separately from unprobed A/A and interleaved A/B rounds."""
    _validate_pool_capacity(engine, config.concurrency)
    sdk_version = f"sqlalchemy-{sqlalchemy.__version__}/asyncpg-{asyncpg.__version__}"

    diagnostics_baseline = await _run_probed_diagnostic(engine, session_factory, baseline_op)
    diagnostics_candidate = await _run_probed_diagnostic(engine, session_factory, candidate_op)

    if has_active_sql_probes(engine):
        raise RuntimeError("SQL diagnostic probes remain attached before warmup")

    for _ in range(config.warmup_iterations):
        for op in (baseline_op, candidate_op, control_op):
            async with session_factory() as session:
                await op(session)

    aa_rounds: list[RoundMetrics] = []
    for round_index in range(config.rounds):
        order = "AA" if round_index % 2 == 0 else "AA_REV"
        for _slot in range(2):
            aa_rounds.append(
                await _measure_round(
                    engine,
                    session_factory,
                    baseline_op,
                    round_index=round_index,
                    phase="aa",
                    execution_order=order,
                    variant="baseline",
                    samples=config.samples_per_round,
                    concurrency=config.concurrency,
                )
            )

    ab_rounds: list[RoundMetrics] = []
    control_rounds: list[RoundMetrics] = []
    for round_index in range(config.rounds):
        if round_index % 2 == 0:
            order = "AB"
            pair: tuple[tuple[BenchmarkVariant, QueryOperation], ...] = (
                ("baseline", baseline_op),
                ("candidate", candidate_op),
            )
        else:
            order = "BA"
            pair = (
                ("candidate", candidate_op),
                ("baseline", baseline_op),
            )
        for variant, op in pair:
            ab_rounds.append(
                await _measure_round(
                    engine,
                    session_factory,
                    op,
                    round_index=round_index,
                    phase="ab",
                    execution_order=order,
                    variant=variant,
                    samples=config.samples_per_round,
                    concurrency=config.concurrency,
                )
            )
        control_rounds.append(
            await _measure_round(
                engine,
                session_factory,
                control_op,
                round_index=round_index,
                phase="control",
                execution_order=order,
                variant="control",
                samples=config.samples_per_round,
                concurrency=config.concurrency,
            )
        )

    baseline_p95s = [r.p95_ms for r in ab_rounds if r.variant == "baseline" and r.raw_latencies_ms]
    candidate_p95s = [
        r.p95_ms for r in ab_rounds if r.variant == "candidate" and r.raw_latencies_ms
    ]
    if baseline_p95s and candidate_p95s and statistics.median(baseline_p95s) > 0:
        observed_ratio = statistics.median(candidate_p95s) / statistics.median(baseline_p95s)
    else:
        observed_ratio = float("inf")

    candidate_failed = any(r.error_count > 0 for r in ab_rounds if r.variant == "candidate")
    regression_detected = observed_ratio > config.max_regression_ratio or candidate_failed

    return BenchmarkReport(
        config=config,
        sdk_version=sdk_version,
        diagnostics_baseline=diagnostics_baseline,
        diagnostics_candidate=diagnostics_candidate,
        aa_rounds=tuple(aa_rounds),
        ab_rounds=tuple(ab_rounds),
        control_rounds=tuple(control_rounds),
        threshold_ratio=config.max_regression_ratio,
        observed_ratio=observed_ratio,
        regression_detected=regression_detected,
    )
