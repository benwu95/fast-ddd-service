import re
from http import HTTPStatus
from typing import Annotated, Any, cast
from urllib.parse import unquote, urljoin, urlsplit

from fastapi import Depends, FastAPI, Header

from fast_ddd_port.problems import (
    PROBLEM_JSON,
    HttpProblem,
    Problem,
    is_problem_media_type,
    replaces_problem_header,
)

_STRONG_ETAG = re.compile(r'^"(\d+)"$')


def parse_if_match(value: str | None) -> int:
    if value is None or not value.strip():
        raise HttpProblem("concurrency.precondition_required")
    match = _STRONG_ETAG.fullmatch(value.strip())
    if match is None:
        raise HttpProblem("concurrency.invalid_if_match", detail=f"unsupported If-Match: {value}")
    try:
        return int(match.group(1))
    except ValueError as error:
        raise HttpProblem(
            "concurrency.invalid_if_match", detail=f"unsupported If-Match: {value}"
        ) from error


def parse_etag(value: str) -> int:
    """Per-item ``etag`` in a batch body; the same format as the If-Match header."""
    return parse_if_match(value)


def _if_match(if_match: Annotated[str | None, Header(alias="If-Match")] = None) -> int:
    return parse_if_match(if_match)


ExpectedVersion = Annotated[int, Depends(_if_match)]


def mark_if_match_required(schema: dict[str, Any]) -> dict[str, Any]:
    """The header is optional in Python (so a missing one is 428, not 422) but required in docs."""
    for path in schema.get("paths", {}).values():
        for operation in path.values():
            for parameter in operation.get("parameters", []):
                if parameter.get("in") == "header" and parameter.get("name") == "If-Match":
                    parameter["required"] = True
    return schema


def _response_at_pointer(schema: dict[str, Any], pointer: str) -> dict[str, Any] | None:
    target: Any = schema
    for part in pointer[1:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(target, dict):
            target = cast(dict[str, Any], target).get(key)
        elif isinstance(target, list):
            try:
                index = int(key)
            except ValueError:
                return None
            entries = cast(list[Any], target)
            if key != str(index) or not 0 <= index < len(entries):
                return None
            target = entries[index]
        else:
            return None
    return cast(dict[str, Any], target) if isinstance(target, dict) else None


def _local_response(
    schema: dict[str, Any], response: dict[str, Any], document_url: str
) -> dict[str, Any]:
    original = response
    description = response.get("description")
    visited: set[str] = set()
    document = urlsplit(document_url)
    document = document._replace(path=unquote(document.path))
    while isinstance(reference := response.get("$ref"), str):
        try:
            target = urlsplit(urljoin(document_url, reference))
        except ValueError:
            return original
        pointer = unquote(target.fragment)
        if (
            target._replace(path=unquote(target.path), fragment="") != document
            or not pointer.startswith("/")
            or pointer in visited
        ):
            return original
        visited.add(pointer)
        resolved = _response_at_pointer(schema, pointer)
        if resolved is None:
            return original
        response = resolved
        if description is None:
            description = response.get("description")
    resolved = dict(response)
    if description is not None:
        resolved["description"] = description
    return resolved


def _problem_response_schema(
    schema: dict[str, Any], response: dict[str, Any], status: str, document_url: str
) -> dict[str, Any]:
    response = _local_response(schema, response, document_url)
    if "$ref" in response:
        return response
    if "description" not in response:
        try:
            response["description"] = HTTPStatus(int(status)).phrase
        except ValueError:
            response["description"] = "Problem response"
    content: dict[str, Any] = response.get("content", {})
    default_media = {"schema": {"$ref": "#/components/schemas/Problem"}}
    problem_content = {
        media_type: {**default_media, **media}
        for media_type, media in content.items()
        if is_problem_media_type(media_type)
    }
    response["content"] = problem_content or {PROBLEM_JSON: default_media}
    headers: dict[str, Any] = response.get("headers", {})
    replacing_body = bool(content) and not problem_content
    retained: dict[str, Any] = {}
    for name, header in headers.items():
        if not problem_content and replaces_problem_header(name, replacing_body=replacing_body):
            continue
        # Filtering trailer fields can change the list or remove it entirely.
        if replacing_body and name.lower() == "trailer":
            header = {"schema": {"type": "string"}}
        retained[name] = header
    response["headers"] = retained
    return response


def _declare_header(headers: dict[str, Any], name: str, **schema: str) -> None:
    if all(existing.lower() != name.lower() for existing in headers):
        headers[name] = {"schema": schema}


def _install_http_responses(schema: dict[str, Any], document_url: str) -> dict[str, Any]:
    components = schema.setdefault("components", {}).setdefault("schemas", {})
    problem = Problem.model_json_schema(
        mode="serialization", ref_template="#/components/schemas/{model}"
    )
    components.update(problem.pop("$defs", {}))
    components["Problem"] = problem
    for path in schema.get("paths", {}).values():
        for raw_operation in path.values():
            if not isinstance(raw_operation, dict) or "responses" not in raw_operation:
                continue
            operation = cast(dict[str, Any], raw_operation)
            responses: dict[str, Any] = operation["responses"]
            statuses = {"400", "401", "403", "404", "405", "409", "422", "500", "503"}
            statuses.update(
                status
                for status in responses
                if status in ("4XX", "5XX") or (status.isdecimal() and 400 <= int(status) < 600)
            )
            if "requestBody" in operation:
                statuses.add("415")
            if any(p.get("name") == "If-Match" for p in operation.get("parameters", [])):
                statuses.update({"412", "428"})
            for status in sorted(statuses):
                responses[status] = _problem_response_schema(
                    schema, responses.get(status, {}), status, document_url
                )
            if "default" not in responses:
                responses["default"] = _problem_response_schema(schema, {}, "default", document_url)
            for status, response in responses.items():
                if "$ref" in response:
                    continue
                headers = response.setdefault("headers", {})
                _declare_header(headers, "X-Trace-Id", type="string")
                if status == "401":
                    _declare_header(headers, "WWW-Authenticate", type="string")
                if status == "405":
                    _declare_header(headers, "Allow", type="string")
                if status == "429":
                    _declare_header(headers, "Retry-After", type="string")
                if status.startswith("2"):
                    body = response.get("content", {}).get("application/json", {}).get("schema", {})
                    model = components.get(body.get("$ref", "").rsplit("/", 1)[-1], body)
                    if "etag" in model.get("properties", {}):
                        _declare_header(headers, "ETag", type="string", pattern=r'^"\d+"$')
                    if status == "201":
                        _declare_header(headers, "Location", type="string", format="uri-reference")
    return schema


def install_openapi_fixups(app: FastAPI) -> None:
    original = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            document_url = app.root_path.rstrip("/") + app.openapi_url if app.openapi_url else ""
            app.openapi_schema = _install_http_responses(
                mark_if_match_required(original()), document_url
            )
        return app.openapi_schema

    app.openapi = openapi
