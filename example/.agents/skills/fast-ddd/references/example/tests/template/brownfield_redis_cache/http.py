from typing import Annotated

from fast_ddd_port.problems import (
    HttpProblem,
    install_problem_handlers,
    kernel_problem,
    make_problem,
    problem_response,
)
from fastapi import Depends, FastAPI, Path, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.responses import JSONResponse

from .read_through import JsonValue, UnencodableValue
from .reports import Principal, ReportController, ReportNotFound

_PRINCIPALS = {
    "alpha-token": Principal("alpha", "alpha-reader"),
    "beta-token": Principal("beta", "beta-reader"),
}
_BEARER = HTTPBearer(auto_error=False)
type KeySegment = Annotated[str, Path(pattern=r"^[a-z][a-z0-9-]{0,31}$")]


def _principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_BEARER)],
) -> Principal:
    if credentials is not None:
        principal = _PRINCIPALS.get(credentials.credentials)
        if principal is not None:
            return principal
    raise HttpProblem("auth.unauthenticated", headers={"WWW-Authenticate": "Bearer"})


def _render_json(value: JsonValue) -> JSONResponse:
    try:
        return JSONResponse(value)
    except (ValueError, RecursionError) as error:
        raise UnencodableValue from error


async def _on_internal_error(_request: Request, _error: Exception) -> JSONResponse:
    return problem_response(kernel_problem("server.internal_error"))


def make_app(controller: ReportController) -> FastAPI:
    app = FastAPI()
    install_problem_handlers(app)
    app.add_exception_handler(UnencodableValue, _on_internal_error)
    app.add_exception_handler(Exception, _on_internal_error)

    @app.get("/tenants/{tenant}/reports/{report_id}")
    async def read_report(
        tenant: KeySegment,
        report_id: KeySegment,
        principal: Annotated[Principal, Depends(_principal)],
    ) -> JSONResponse:
        try:
            return await controller.read(principal, tenant, report_id, _render_json)
        except ReportNotFound:
            return problem_response(
                make_problem(code="reports.not_found", title="Report not found", status=404)
            )

    return app
