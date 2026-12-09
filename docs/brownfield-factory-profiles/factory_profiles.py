"""An opt-in factory example with public routes that serve synthetic data."""

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from fast_ddd_port.problems import install_problem_handlers
from fastapi import FastAPI
from pydantic import Field

from app.bootstrap import Runtime
from app.settings import Settings


class AdoptionSettings(Settings):
    adoption_export_limit: int = Field(default=100, ge=1, le=1000)


@dataclass(slots=True)
class AdoptionRuntime(Runtime):
    metrics: Callable[[str], None] | None = field(default=None, kw_only=True)


class Feature(StrEnum):
    ORDERS = "orders"
    HISTORY = "history"
    EXPORT = "export"


LEGACY = frozenset({Feature.ORDERS})
WITH_EXPORT = LEGACY | {Feature.EXPORT}
ALL_CURRENT = frozenset(Feature)


def create_app(profile: frozenset[Feature], settings: AdoptionSettings) -> FastAPI:
    app = FastAPI()
    install_problem_handlers(app)

    if Feature.ORDERS in profile:

        @app.get("/orders")
        def orders() -> dict[str, str]:
            return {"status": "available"}

    if Feature.HISTORY in profile:

        @app.get("/orders/history")
        def history() -> list[str]:
            return []

    if Feature.EXPORT in profile:

        @app.post("/orders/export")
        def export() -> dict[str, int]:
            return {"limit": settings.adoption_export_limit}

    return app
