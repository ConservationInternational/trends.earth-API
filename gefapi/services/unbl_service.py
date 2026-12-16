"""STAC gateway."""

from datetime import datetime
import http.client
import json
import logging
import math
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from gevent import Timeout
from werkzeug.datastructures import MultiDict

from gefapi.config import SETTINGS

logger = logging.getLogger(__name__)
UPSTREAM = "https://stac.api.unbiodiversitylab.org"
GATEWAY_PREFIX = "/api/v1/data/unbl"
COLLECTIONS = frozenset(
    {
        "iceed-weplan-forests",
        "naturemap-areas-global-significance-for-restoration",
        "usgs-world-terrestrial-ecosystems",
    }
)
MAX_BYTES = 10 * 1024 * 1024
MAX_PAGE_SIZE = 100
DEADLINE = 30
_IDENTIFIER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,255}\Z")
_NAVIGATION = frozenset(
    {
        "self",
        "root",
        "parent",
        "child",
        "collection",
        "item",
        "items",
        "next",
        "prev",
        "previous",
        "first",
        "last",
        "search",
        "data",
        "conformance",
    }
)


class UNBLError(Exception):
    def __init__(self, status, detail, retry_after=None):
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.retry_after = retry_after


def _identifier(value):
    return bool(_IDENTIFIER.fullmatch(value)) and ".." not in value


def _collection_path(collection_id, subpath=None):
    if collection_id not in COLLECTIONS:
        raise UNBLError(404, "Collection not found")
    path = "/collections/" + quote(collection_id, safe="")
    if subpath is not None:
        if not subpath or len(subpath) > 4096:
            raise UNBLError(404, "Resource not found")
        segments = subpath.split("/")
        if len(segments) > 16 or not all(_identifier(segment) for segment in segments):
            raise UNBLError(404, "Resource not found")
        path += "/" + "/".join(quote(segment, safe="") for segment in segments)
    return path


def _path(collection_id, operation, item_id, subpath=None):
    if operation == "proxy":
        return _collection_path(collection_id, subpath)
    if collection_id not in COLLECTIONS:
        raise UNBLError(404, "Collection not found")
    path = "/collections/" + quote(collection_id, safe="")
    if operation in ("items", "item"):
        path += "/items"
    if operation == "item":
        if not item_id or not _identifier(item_id):
            raise UNBLError(404, "Item not found")
        path += "/" + quote(item_id, safe="")
    return path


def _query(args, operation):
    if args and operation != "items":
        raise UNBLError(400, "This endpoint does not accept query parameters")
    values = {}
    for key, entries in args.lists():
        if (
            key not in {"limit", "bbox", "datetime"}
            or len(entries) != 1
        ):
            raise UNBLError(400, "Unsupported or repeated query parameter")
        value = entries[0]
        if not value or len(value) > 4096 or any(ord(char) < 32 for char in value):
            raise UNBLError(400, "Invalid query parameter")
        if key == "limit":
            if (
                not value.isascii()
                or not value.isdecimal()
                or not 1 <= int(value) <= MAX_PAGE_SIZE
            ):
                raise UNBLError(400, "limit must be between 1 and 100")
        elif key == "bbox":
            try:
                bounds = [float(part) for part in value.split(",")]
            except ValueError:
                raise UNBLError(400, "Invalid bbox") from None
            if (
                len(bounds) != 4
                or not all(math.isfinite(part) for part in bounds)
                or not -180 <= bounds[0] <= 180
                or not -180 <= bounds[2] <= 180
                or not -90 <= bounds[1] <= bounds[3] <= 90
            ):
                raise UNBLError(
                    400, "bbox must contain west,south,east,north in degrees"
                )
        elif key == "datetime":
            parts = value.split("/")
            try:
                if len(parts) > 2 or all(part == ".." for part in parts):
                    raise ValueError
                for part in parts:
                    if part != "..":
                        datetime.fromisoformat(part)
            except ValueError:
                raise UNBLError(400, "Invalid datetime or datetime interval") from None
        values[key] = value
    if operation == "items":
        values.setdefault("limit", str(MAX_PAGE_SIZE))
    return urlencode(values)


def _configuration():
    config = SETTINGS["UNBL"]
    if not config["ENABLED"]:
        raise UNBLError(503, "UNBL access is disabled")
    key = config.get("API_KEY") or ""
    key_file = config.get("API_KEY_FILE")
    if key_file:
        try:
            with open(key_file, encoding="utf-8") as source:
                key = source.read(8193).strip()
        except (OSError, UnicodeError):
            logger.error("UNBL API key file could not be read")
            raise UNBLError(503, "UNBL is not configured") from None
    public = SETTINGS.get("API_PUBLIC_URL") or ""
    try:
        parsed = urlsplit(public)
        port = parsed.port
    except ValueError:
        logger.error("UNBL public API URL is invalid")
        raise UNBLError(503, "UNBL is not configured") from None
    if (
        not key
        or len(key) > 8192
        or any(ord(char) < 33 or ord(char) > 126 for char in key)
        or parsed.scheme != "https"
        or not parsed.netloc
        or not parsed.hostname
        or port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
    ):
        logger.error("UNBL configuration is missing or invalid")
        raise UNBLError(503, "UNBL is not configured")
    return key, public.rstrip("/")


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch(url, key):
    outbound = Request(  # noqa: S310 -- URL built from the fixed HTTPS origin.
        url,
        headers={
            "X-API-Key": key,
            "Accept": "application/geo+json, application/json, application/schema+json",
            "Accept-Encoding": "identity",
            "User-Agent": "Trends.Earth-UNBL-gateway",
        },
        method="GET",
    )
    # No environment proxies, redirects, cookies, or caller-supplied headers.
    opener = build_opener(ProxyHandler({}), _NoRedirects())
    try:
        # Production runs gevent workers; this bounds even slow-drip responses.
        with (
            Timeout(DEADLINE, UNBLError(504, "UNBL request timed out")),
            opener.open(outbound, timeout=5) as response,
        ):
            if response.status != 200:
                raise UNBLError(502, "Unexpected UNBL response")
            if (
                response.headers.get_content_type()
                not in (
                    "application/json",
                    "application/geo+json",
                    "application/schema+json",
                )
                or response.headers.get("Content-Encoding", "identity").lower()
                != "identity"
            ):
                raise UNBLError(502, "Invalid UNBL response format")
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise UNBLError(502, "UNBL response is too large")
            try:
                payload = json.loads(body)
            except (ValueError, UnicodeError, RecursionError):
                raise UNBLError(502, "Invalid UNBL JSON response") from None
            return payload, response.headers.get_content_type()
    except HTTPError as exc:
        status = exc.code
        retry = exc.headers.get("Retry-After", "")
        exc.close()
        if status == 404:
            raise UNBLError(404, "UNBL resource not found") from None
        if status == 429:
            retry_after = (
                min(max(int(retry), 1), 300)
                if retry.isascii() and retry.isdecimal() and len(retry) < 5
                else 60
            )
            raise UNBLError(
                503, "UNBL request allowance exceeded", retry_after
            ) from None
        if status in (401, 403):
            logger.error("UNBL server credential was rejected")
        raise UNBLError(502, "UNBL upstream request failed") from None
    except (TimeoutError, URLError, OSError, http.client.HTTPException) as exc:
        timed_out = isinstance(exc, TimeoutError) or (
            isinstance(exc, URLError) and isinstance(exc.reason, TimeoutError)
        )
        raise UNBLError(
            504 if timed_out else 502,
            "UNBL request timed out" if timed_out else "UNBL upstream request failed",
        ) from None


def _rewrite_links(document, upstream_url, public):
    if "links" not in document:
        return
    links = document["links"]
    if not isinstance(links, list):
        raise UNBLError(502, "Invalid UNBL STAC links")
    rewritten = []
    for link in links:
        if not isinstance(link, dict) or not isinstance(link.get("href"), str):
            raise UNBLError(502, "Invalid UNBL STAC link")
        try:
            target = urlsplit(urljoin(upstream_url, link["href"]))
            if target.netloc.lower() != urlsplit(UPSTREAM).netloc:
                if link.get("rel") not in _NAVIGATION:
                    rewritten.append(link)
                continue
            if (
                target.scheme != "https"
                or target.fragment
                or link.get("method", "GET") != "GET"
            ):
                continue
            parts = [unquote(part) for part in target.path.strip("/").split("/")]
            if (
                len(parts) < 2
                or parts[0] != "collections"
                or parts[1] not in COLLECTIONS
                or len(target.query) > 8192
            ):
                continue
            if len(parts) == 2:
                operation = "collection"
                path = _collection_path(parts[1])
            else:
                subpath = "/".join(parts[2:])
                path = _collection_path(parts[1], subpath)
                operation = (
                    "items"
                    if parts[2:] == ["items"]
                    else "item"
                    if len(parts[2:]) == 2 and parts[2] == "items"
                    else "proxy"
                )
            args = MultiDict(
                parse_qsl(target.query, keep_blank_values=True, max_num_fields=10)
            )
            query = _query(args, operation)
        except (ValueError, UNBLError):
            raise UNBLError(502, "Unsupported UNBL navigation link") from None
        rewritten.append(
            {
                **link,
                "href": public + GATEWAY_PREFIX + path + ("?" + query if query else ""),
            }
        )
    document["links"] = rewritten


def _validate_document(document, collection_id, operation, item_id=None):
    if operation == "proxy":
        valid = isinstance(document, (dict, list))
        if isinstance(document, dict) and document.get("type") == "FeatureCollection":
            valid = (
                isinstance(document.get("features"), list)
                and len(document["features"]) <= MAX_PAGE_SIZE
            )
        if not valid:
            raise UNBLError(502, "Invalid UNBL JSON document")
        return
    if not isinstance(document, dict):
        raise UNBLError(502, "Invalid UNBL STAC document")
    if operation == "collection":
        valid = (
            document.get("type") == "Collection" and document.get("id") == collection_id
        )
    elif operation == "items":
        valid = (
            document.get("type") == "FeatureCollection"
            and isinstance(document.get("features"), list)
            and len(document["features"]) <= MAX_PAGE_SIZE
        )
    else:
        valid = (
            document.get("type") == "Feature"
            and isinstance(document.get("id"), str)
            and document.get("collection") == collection_id
            and (item_id is None or document["id"] == item_id)
        )
    if not valid:
        raise UNBLError(502, "Invalid UNBL STAC document")


def get_stac(collection_id, operation, item_id, args, subpath=None):
    path = _path(collection_id, operation, item_id, subpath)
    query = _query(args, operation)
    key, public = _configuration()
    url = UPSTREAM + path + ("?" + query if query else "")
    started = time.monotonic()
    payload, content_type = _fetch(url, key)
    _validate_document(payload, collection_id, operation, item_id)
    if isinstance(payload, dict):
        _rewrite_links(payload, url, public)
    if operation == "items" or (
        operation == "proxy"
        and isinstance(payload, dict)
        and payload.get("type") == "FeatureCollection"
    ):
        for feature in payload["features"]:
            _validate_document(feature, collection_id, "item")
            _rewrite_links(feature, url, public)
    if time.monotonic() - started > DEADLINE:
        raise UNBLError(504, "UNBL request timed out")
    return payload, content_type
