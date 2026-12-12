from typing import Any

from fastapi import FastAPI, Response
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient

from fast_ddd_port.models import RequestModel, ResponseModel
from fast_ddd_port.preconditions import ExpectedVersion, install_openapi_fixups


class Resource(ResponseModel):
    etag: str


class Change(RequestModel):
    display_name: str


def test_openapi_declares_shared_problem_media_headers_and_retains_success_models() -> None:
    app = FastAPI()

    @app.post("/resources", status_code=201)
    async def create(body: Change, response: Response) -> Resource:
        del body
        response.headers["Location"] = "/resources/1"
        return Resource(etag='"1"')

    @app.patch("/resources/{resource_id}")
    async def change(resource_id: str, body: Change, version: ExpectedVersion) -> Resource:
        del resource_id, body
        return Resource(etag=f'"{version}"')

    install_openapi_fixups(app)
    schema = app.openapi()
    for operation in (
        schema["paths"]["/resources"]["post"],
        schema["paths"]["/resources/{resource_id}"]["patch"],
    ):
        for status in ("400", "401", "403", "404", "405", "409", "422", "500", "503"):
            response = operation["responses"][status]
            assert response["content"] == {
                "application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}},
            }
            assert "X-Trace-Id" in response["headers"]
        assert "WWW-Authenticate" in operation["responses"]["401"]["headers"]
        assert "Allow" in operation["responses"]["405"]["headers"]
    created = schema["paths"]["/resources"]["post"]["responses"]["201"]
    assert created["content"]["application/json"]["schema"]["$ref"].endswith("/Resource")
    assert {"Location", "ETag", "X-Trace-Id"} <= created["headers"].keys()
    changed = schema["paths"]["/resources/{resource_id}"]["patch"]
    assert changed["parameters"][1]["required"] is True
    assert {"412", "428"} <= changed["responses"].keys()
    assert schema["components"]["schemas"]["Problem"]["properties"]["traceId"]
    assert schema["components"]["schemas"]["FieldError"]["properties"]["pointer"]
    assert app.openapi() is schema


def test_openapi_normalizes_error_refs_and_preserves_problem_extensions() -> None:
    app = FastAPI(openapi_url="/spec/schema.json", root_path="/service")
    media = {
        "schema": {"type": "object", "required": ["windowSeconds"]},
        "example": {
            "type": "/problems/example",
            "title": "Example",
            "status": 418,
            "windowSeconds": 5,
        },
    }
    parameterized_media = {**media, "example": {**media["example"], "status": 419}}
    responses: dict[int | str, dict[str, Any]] = {
        429: {"$ref": "#/components/responses/Alias", "description": "Try later"},
        430: {"$ref": "./schema.json#/components/responses/Alias"},
        431: {"$ref": "#%2Fcomponents%2Fresponses%2FAlias"},
        432: {"$ref": "/service/spec/schema.json#/components/responses/Alias"},
        433: {"$ref": "#/x-http-responses/0"},
        418: {"content": {"application/problem+json": media}},
        419: {"content": {"application/problem+json; charset=utf-8": parameterized_media}},
        200: {"$ref": "#/components/responses/Shared"},
    }

    @app.get("/resource", responses=responses)
    async def resource() -> None:
        pass

    original = app.openapi
    shared = {
        "description": "Shared response",
        "content": {"text/plain": {"schema": {"type": "string"}}},
        "headers": {
            "retry-after": {"schema": {"type": "integer"}},
            "Content-Digest": {"schema": {"type": "string"}},
        },
    }

    def with_components() -> dict[str, Any]:
        schema = original()
        schema.setdefault("components", {})["responses"] = {
            "Shared": shared,
            "Alias": {"$ref": "#/components/responses/Shared"},
        }
        schema["x-http-responses"] = [shared]
        return schema

    app.openapi = with_components
    install_openapi_fixups(app)

    schema = app.openapi()
    actual = schema["paths"]["/resource"]["get"]["responses"]
    rate = actual["429"]
    assert "$ref" not in rate
    assert rate["description"] == "Try later"
    assert rate["content"] == {
        "application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}
    }
    assert rate["headers"] == {
        "retry-after": {"schema": {"type": "integer"}},
        "X-Trace-Id": {"schema": {"type": "string"}},
    }
    for status in ("430", "431", "432", "433"):
        assert "$ref" not in actual[status]
        assert actual[status]["content"] == rate["content"]
        assert actual[status]["headers"] == rate["headers"]
    assert actual["418"]["content"] == {"application/problem+json": media}
    assert actual["419"]["content"] == {
        "application/problem+json; charset=utf-8": parameterized_media
    }
    assert actual["200"]["$ref"] == "#/components/responses/Shared"
    assert schema["components"]["responses"]["Shared"]["content"] == {
        "text/plain": {"schema": {"type": "string"}}
    }
    assert schema["components"]["responses"]["Shared"]["headers"] == {
        "retry-after": {"schema": {"type": "integer"}},
        "Content-Digest": {"schema": {"type": "string"}},
    }


def test_openapi_preserves_a_declared_default_and_cross_document_reference() -> None:
    app = FastAPI()
    reference = "./shared-responses.json#/components/responses/Limited"
    location = {"schema": {"type": "string", "format": "uri-reference"}}

    @app.get(
        "/redirect",
        responses={"default": {"description": "Redirect", "headers": {"Location": location}}},
    )
    async def redirect() -> RedirectResponse:
        return RedirectResponse("/destination")

    @app.get("/external", responses={429: {"$ref": reference}})
    async def external() -> None:
        pass

    install_openapi_fixups(app)
    response = TestClient(app).get("/redirect", follow_redirects=False)
    assert response.status_code == 307
    assert response.content == b""
    assert response.headers["Location"] == "/destination"

    paths = app.openapi()["paths"]
    redirects = paths["/redirect"]["get"]["responses"]["default"]
    assert redirects["description"] == "Redirect"
    assert redirects["headers"]["Location"] == location
    linked = paths["/external"]["get"]["responses"]["429"]
    assert (redirects.get("content"), linked.get("$ref"), linked.get("content")) == (
        None,
        reference,
        None,
    )


def test_error_etag_tracks_the_declared_representation() -> None:
    app = FastAPI()
    headers = {name: {"schema": {"type": "string"}} for name in ("eTaG", "Retry-After")}
    plain: dict[str, Any] = {"headers": headers, "content": {"text/plain": {}}}
    problem: dict[str, Any] = {"headers": headers, "content": {"application/problem+json": {}}}

    @app.get("/retry", responses={503: plain, 412: plain})
    async def retry() -> None:
        pass

    @app.get("/explicit", responses={412: problem, 409: {"headers": headers}})
    async def explicit() -> None:
        pass

    install_openapi_fixups(app)
    paths = app.openapi()["paths"]
    for status in ("503", "412"):
        error = paths["/retry"]["get"]["responses"][status]
        assert set(error["content"]) == {"application/problem+json"}
        assert "Retry-After" in error["headers"]
        assert "eTaG" not in error["headers"]
    for status in ("412", "409"):
        assert paths["/explicit"]["get"]["responses"][status]["headers"]["eTaG"] == headers["eTaG"]


def test_rewritten_trailer_declaration_allows_filtered_or_absent_fields() -> None:
    app = FastAPI()
    trailer = {
        "required": True,
        "schema": {"type": "string", "enum": ["ETag", "Server-Timing, ETag"]},
    }
    headers = {"tRaIler": trailer}
    responses: dict[int | str, dict[str, Any]] = {
        200: {"headers": headers},
        409: {"headers": headers},
        412: {"headers": headers, "content": {"application/problem+json": {}}},
        503: {"headers": headers, "content": {"text/plain": {}}},
    }

    @app.get("/trailers", responses=responses)
    async def route() -> None:
        pass

    install_openapi_fixups(app)
    actual = app.openapi()["paths"]["/trailers"]["get"]["responses"]
    for status in ("200", "409", "412"):
        assert actual[status]["headers"]["tRaIler"] == trailer
    assert actual["503"]["headers"]["tRaIler"] == {"schema": {"type": "string"}}
