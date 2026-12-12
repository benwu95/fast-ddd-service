import logging

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fast_ddd_port.problems import (
    http_status_problem,
    is_problem_media_type,
    kernel_problem,
    problem_response,
    retained_problem_headers,
)

logger = logging.getLogger(__name__)


class ProblemResponseSender:
    """Normalize HTTP errors while preserving the upstream response lifecycle."""

    def __init__(self, scope: Scope, send: Send) -> None:
        self.started = False
        self._head = scope["method"] == "HEAD"
        self._send = send
        self._replacement: bytes | memoryview | None = None

    async def __call__(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            status: int = message["status"]
            if 400 <= status < 600:
                headers: list[tuple[bytes, bytes]] = list(message.get("headers", ()))
                if not any(
                    name.lower() == b"content-type"
                    and is_problem_media_type(value.decode("latin-1"))
                    for name, value in headers
                ):
                    response = problem_response(
                        http_status_problem(status), headers, replacing_body=True
                    )
                    self._replacement = b"" if self._head else response.body
                    headers = response.raw_headers
                message = {**message, "headers": headers}
            self.started = True
        elif self._replacement is not None and message["type"] in (
            "http.response.body",
            "http.response.pathsend",
            "http.response.zerocopysend",
        ):
            if message.get("more_body", False):
                return
            message = {"type": "http.response.body", "body": self._replacement}
        elif self._replacement is not None and message["type"] == "http.response.trailers":
            retained = retained_problem_headers(message.get("headers", ()), replacing_body=True)
            message = {**message, "headers": list(retained)}
        await self._send(message)


async def serve_problem_http(app: ASGIApp, scope: Scope, receive: Receive, send: Send) -> None:
    """Apply the shared representation at an explicitly composed ASGI boundary."""
    if scope["type"] != "http":
        await app(scope, receive, send)
        return

    sender = ProblemResponseSender(scope, send)
    try:
        await app(scope, receive, sender)
    except Exception:
        logger.exception("unhandled ASGI HTTP error")
        if sender.started:
            raise
        response = problem_response(kernel_problem("server.internal_error"))
        if scope["method"] == "HEAD":
            response.body = b""
        await response(scope, receive, send)
