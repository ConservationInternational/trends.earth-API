"""UNBL authentication and bounded forwarding."""

from datetime import timedelta
from email.message import Message
import io
import json
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from flask_jwt_extended import create_access_token, decode_token
import gevent
import pytest

from gefapi import db
from gefapi.config import SETTINGS
from gefapi.models import OAuthClient, User
from gefapi.services import unbl_service as service
from gefapi.services.oidc_service import issue_token

COLLECTION = "iceed-weplan-forests"
PATH = f"{service.GATEWAY_PREFIX}/collections/{COLLECTION}"
ITEMS = PATH + "/items"
KEY = "test-unbl-server-key"
SIGNED = "https://example.blob.core.windows.net/raster.tif?sp=r&sig=a%2Bb%3D&se=soon"


def _items():
    return {"type": "FeatureCollection", "features": [], "links": []}


def _item():
    return {
        "type": "Feature",
        "id": "test-item",
        "collection": COLLECTION,
        "assets": {"data": {"href": SIGNED}},
        "links": [],
    }


def _response(
    payload=None, *, raw=None, content_type="application/geo+json", **headers
):
    response = io.BytesIO(
        raw
        if raw is not None
        else json.dumps(payload if payload is not None else _items()).encode()
    )
    response.status = 200
    response.headers = Message()
    response.headers["Content-Type"] = content_type
    for name, value in headers.items():
        response.headers[name] = value
    return response


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setitem(
        SETTINGS,
        "UNBL",
        {
            "ENABLED": True,
            "API_KEY": KEY,
            "API_KEY_FILE": None,
        },
    )
    monkeypatch.setitem(SETTINGS, "API_PUBLIC_URL", "https://api.example.test")


@pytest.fixture
def upstream(monkeypatch):
    opener = Mock()
    opener.open.side_effect = lambda *args, **kwargs: _response()
    monkeypatch.setattr(service, "build_opener", Mock(return_value=opener))
    return opener


@pytest.fixture
def headers(configured, rate_limiting_disabled, regular_user):
    return {"Authorization": f"Bearer {create_access_token(identity=regular_user.id)}"}


@pytest.mark.parametrize("collection", sorted(service.COLLECTIONS))
def test_collections_use_only_server_key(
    client, headers, upstream, configured, collection
):
    response = client.get(
        f"{service.GATEWAY_PREFIX}/collections/{collection}/items",
        headers={**headers, "X-API-Key": "caller-key", "Cookie": "caller-cookie"},
    )
    assert response.status_code == 200
    assert response.json == _items()
    assert response.mimetype == "application/geo+json"
    assert response.headers["Cache-Control"] == "private, no-store"
    outbound = upstream.open.call_args.args[0]
    assert (
        outbound.full_url
        == f"{service.UPSTREAM}/collections/{collection}/items?limit=100"
    )
    sent = {key.lower(): value for key, value in outbound.header_items()}
    assert sent["x-api-key"] == KEY
    assert "authorization" not in sent
    assert "cookie" not in sent
    assert sent["accept-encoding"] == "identity"


@pytest.mark.parametrize(
    "kind",
    ["missing", "expired", "invalid", "inactive", "version", "purpose", "revoked"],
)
def test_bad_auth_never_contacts_unbl(
    client, headers, upstream, configured, regular_user, monkeypatch, kind
):
    request_headers = headers.copy()
    if kind == "missing":
        request_headers = {}
    elif kind == "invalid":
        request_headers["Authorization"] = "Bearer not-a-token"
    elif kind == "expired":
        token = create_access_token(
            identity=regular_user.id, expires_delta=timedelta(seconds=-1)
        )
        request_headers["Authorization"] = f"Bearer {token}"
    elif kind == "purpose":
        token = create_access_token(
            identity=regular_user.id, additional_claims={"purpose": "execution"}
        )
        request_headers["Authorization"] = f"Bearer {token}"
    elif kind == "inactive":
        User.query.filter_by(id=regular_user.id).update({"is_active": False})
        db.session.commit()
    elif kind == "version":
        User.query.filter_by(id=regular_user.id).update(
            {"auth_version": User.auth_version + 1}
        )
        db.session.commit()
    elif kind == "revoked":
        claims = decode_token(headers["Authorization"].removeprefix("Bearer "))
        monkeypatch.setattr(
            "gefapi.is_token_in_blocklist", lambda jti: jti == claims["jti"]
        )
    response = client.get(ITEMS, headers=request_headers)
    assert response.status_code == 401
    assert response.headers["Cache-Control"] == "private, no-store"
    upstream.open.assert_not_called()


@pytest.mark.parametrize(
    "scope,expected",
    [("unbl:read", 200), ("all", 200), ("", 200), ("execution:read", 403)],
)
def test_service_scopes(client, headers, upstream, regular_user, scope, expected):
    token = create_access_token(
        identity=regular_user.id,
        additional_claims={"grant_type": "client_credentials", "scopes": scope},
    )
    response = client.get(ITEMS, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == expected
    assert upstream.open.call_count == (1 if expected == 200 else 0)


def test_oidc_scope_and_live_client_revocation(client, headers, upstream, regular_user):
    oauth = OAuthClient(
        name="UNBL test",
        client_id="unbl-test",
        redirect_uris="https://client.test/cb",
        audience="unbl-test",
        scopes="openid email profile unbl:read",
        is_public=False,
    )
    db.session.add(oauth)
    db.session.commit()
    token = issue_token(regular_user, oauth, "access_token", 300, oauth.scopes)
    oidc_headers = {"Authorization": f"Bearer {token}"}
    assert client.get(ITEMS, headers=oidc_headers).status_code == 200
    oauth.scopes = "openid email profile"
    db.session.commit()
    assert client.get(ITEMS, headers=oidc_headers).status_code == 403
    assert upstream.open.call_count == 1


@pytest.mark.parametrize(
    "suffix",
    [
        "/collections/other/items",
        "/search",
        f"/collections/{COLLECTION}/items/%252e%252e",
        f"/collections/{COLLECTION}/items/%2e%2e",
        f"/collections/{COLLECTION}/items/a%252fb",
        f"/collections/{COLLECTION}/queryables/%252e%252e",
    ],
)
def test_unsupported_paths_are_not_forwarded(client, headers, upstream, suffix):
    assert (
        client.get(service.GATEWAY_PREFIX + suffix, headers=headers).status_code == 404
    )
    upstream.open.assert_not_called()


def test_catch_all_forwards_queryables_with_schema_media_type(
    client, headers, upstream
):
    schema = {"type": "object", "properties": {"datetime": {"type": "string"}}}
    upstream.open.side_effect = lambda *args, **kwargs: _response(
        schema, content_type="application/schema+json"
    )
    response = client.get(
        f"{PATH}/queryables",
        headers=headers,
    )
    assert response.status_code == 200
    assert response.mimetype == "application/schema+json"
    assert response.json == schema
    assert (
        upstream.open.call_args.args[0].full_url
        == f"{service.UPSTREAM}/collections/{COLLECTION}/queryables"
    )


def test_catch_all_rejects_unverified_query_parameters(
    client, headers, upstream
):
    response = client.get(f"{PATH}/queryables?unsupported=value", headers=headers)
    assert response.status_code == 400
    upstream.open.assert_not_called()


@pytest.mark.parametrize(
    "method", ["post", "put", "patch", "delete", "head", "options"]
)
def test_only_get_contacts_upstream(client, headers, upstream, method):
    response = getattr(client, method)(ITEMS, headers=headers)
    assert response.status_code == (200 if method == "options" else 405)
    upstream.open.assert_not_called()


@pytest.mark.parametrize(
    "query",
    [
        "limit=0",
        "limit=101",
        "limit=-1",
        "limit=1&limit=2",
        "url=https://evil.test",
        "collections=other",
        "bbox=NaN,0,1,1",
        "bbox=0,30,1,20",
        "bbox=0,1,2",
        "datetime=not-a-date",
        "datetime=../..",
        "ids=valid-item-id",
        "token=cursor",
    ],
)
def test_invalid_queries_never_dispatch(client, headers, upstream, configured, query):
    assert client.get(ITEMS + "?" + query, headers=headers).status_code == 400
    upstream.open.assert_not_called()


def test_supported_query_parameters_are_encoded(client, headers, upstream):
    query = {
        "limit": "10",
        "bbox": "170,-10,-170,10",
        "datetime": "2020-01-01T00:00:00Z/..",
    }
    assert client.get(ITEMS, query_string=query, headers=headers).status_code == 200
    assert parse_qs(urlsplit(upstream.open.call_args.args[0].full_url).query) == {
        key: [value] for key, value in query.items()
    }


def test_navigation_rewriting_preserves_assets_and_attribution(
    client, headers, upstream
):
    feature = _item()
    feature["links"] = [{"rel": "self", "href": "items/test-item"}]
    document = _items()
    document["features"] = [feature]
    document["links"] = [
        {"rel": "self", "href": service.UPSTREAM + f"/collections/{COLLECTION}/items"},
        {"rel": "next", "href": "?limit=10"},
        {"rel": "root", "href": "/"},
        {"rel": "search", "href": "/search"},
        {"rel": "child", "href": "/collections/not-approved/items"},
        {
            "rel": "http://www.opengis.net/def/rel/ogc/1.0/queryables",
            "href": service.UPSTREAM + f"/collections/{COLLECTION}/queryables",
        },
        {"rel": "next", "href": "https://evil.test/collect-token"},
        {"rel": "license", "href": "https://licenses.test/license"},
    ]
    upstream.open.side_effect = lambda *args, **kwargs: _response(document)
    response = client.get(ITEMS, headers={**headers, "Host": "evil.test"})
    assert response.status_code == 200
    payload = response.json
    assert payload["features"][0]["assets"]["data"]["href"] == SIGNED
    assert [link["rel"] for link in payload["links"]] == [
        "self",
        "next",
        "http://www.opengis.net/def/rel/ogc/1.0/queryables",
        "license",
    ]
    assert (
        payload["links"][1]["href"]
        == f"https://api.example.test{ITEMS}?limit=10"
    )
    assert (
        payload["links"][2]["href"]
        == f"https://api.example.test{PATH}/queryables"
    )
    assert (
        payload["features"][0]["links"][0]["href"]
        == f"https://api.example.test{ITEMS}/test-item"
    )
    assert KEY not in response.get_data(as_text=True)


@pytest.mark.parametrize("operation", ["collection", "item"])
def test_collection_and_item_routes(client, headers, upstream, operation):
    payload = (
        {"type": "Collection", "id": COLLECTION}
        if operation == "collection"
        else _item()
    )
    upstream.open.side_effect = lambda *args, **kwargs: _response(payload)
    path = PATH if operation == "collection" else ITEMS + "/test-item"
    assert client.get(path, headers=headers).status_code == 200
    assert client.get(path + "?token=a", headers=headers).status_code == 400
    assert upstream.open.call_count == 1


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"type": "FeatureCollection", "features": "not-a-list"},
        {
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "collection": "other"}],
        },
        {"type": "FeatureCollection", "features": [], "links": ["bad-link"]},
    ],
)
def test_malformed_stac_is_an_upstream_error(client, headers, upstream, payload):
    upstream.open.side_effect = lambda *args, **kwargs: _response(payload)
    assert client.get(ITEMS, headers=headers).status_code == 502


@pytest.mark.parametrize(
    "status,expected",
    [
        (301, 502),
        (302, 502),
        (401, 502),
        (403, 502),
        (404, 404),
        (429, 503),
        (500, 502),
    ],
)
def test_upstream_errors_are_sanitized(
    client, headers, upstream, status, expected, caplog
):
    raw = io.BytesIO(f"{KEY} {SIGNED}".encode())
    upstream.open.side_effect = HTTPError(
        service.UPSTREAM, status, KEY, {"Retry-After": "9999"}, raw
    )
    response = client.get(ITEMS, headers=headers)
    assert response.status_code == expected
    assert raw.closed
    assert KEY not in response.get_data(as_text=True) + caplog.text
    assert SIGNED not in response.get_data(as_text=True) + caplog.text
    if status == 429:
        assert response.headers["Retry-After"] == "300"
    handlers = service.build_opener.call_args.args
    assert any(isinstance(handler, service._NoRedirects) for handler in handlers)


@pytest.mark.parametrize(
    "failure,expected",
    [
        (TimeoutError("secret"), 504),
        (URLError(TimeoutError()), 504),
        (URLError("secret"), 502),
    ],
)
def test_network_failures(client, headers, upstream, configured, failure, expected):
    upstream.open.side_effect = failure
    assert client.get(ITEMS, headers=headers).status_code == expected


def test_total_deadline(client, headers, upstream, monkeypatch):
    monkeypatch.setattr(service, "DEADLINE", 0.01)
    upstream.open.side_effect = lambda *args, **kwargs: gevent.sleep(1)
    assert client.get(ITEMS, headers=headers).status_code == 504


@pytest.mark.parametrize("kind", ["large", "json", "content-type", "compressed"])
def test_bounded_response_validation(client, headers, upstream, monkeypatch, kind):
    if kind == "large":
        monkeypatch.setattr(service, "MAX_BYTES", 10)
        response = _response(raw=b"x" * 11)
    elif kind == "json":
        response = _response(raw=b"not json")
    elif kind == "content-type":
        response = _response(content_type="text/html")
    else:
        response = _response(**{"Content-Encoding": "gzip"})
    upstream.open.side_effect = None
    upstream.open.return_value = response
    assert client.get(ITEMS, headers=headers).status_code == 502
    assert response.closed


def test_key_file_rotation_and_missing_file(
    client, headers, upstream, tmp_path, monkeypatch
):
    path = tmp_path / "key"
    path.write_text("first-key\n")
    monkeypatch.setitem(SETTINGS["UNBL"], "API_KEY_FILE", str(path))
    assert client.get(ITEMS, headers=headers).status_code == 200
    assert upstream.open.call_args.args[0].get_header("X-api-key") == "first-key"
    path.write_text("rotated-key\n")
    assert client.get(ITEMS, headers=headers).status_code == 200
    assert upstream.open.call_args.args[0].get_header("X-api-key") == "rotated-key"
    path.unlink()
    assert client.get(ITEMS, headers=headers).status_code == 503
    assert upstream.open.call_count == 2


@pytest.mark.parametrize(
    "setting,value",
    [("ENABLED", False), ("API_KEY", ""), ("API_KEY", "bad\nkey")],
)
def test_unconfigured_feature_never_dispatches(
    client, headers, upstream, configured, monkeypatch, setting, value
):
    monkeypatch.setitem(SETTINGS["UNBL"], setting, value)
    assert client.get(ITEMS, headers=headers).status_code == 503
    upstream.open.assert_not_called()
