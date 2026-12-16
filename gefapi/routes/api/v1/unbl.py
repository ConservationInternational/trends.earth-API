"""Authenticated, read-only access to approved UNBL STAC collections."""

import logging
import time

from flask import jsonify, request
from flask_jwt_extended import current_user

from gefapi.routes.api.v1 import endpoints, error
from gefapi.services.unbl_service import (
    GATEWAY_PREFIX,
    UNBLError,
    get_stac,
)
from gefapi.utils.bearer_auth import bearer_required
from gefapi.utils.scopes import require_scope

logger = logging.getLogger(__name__)


@endpoints.after_app_request
def unbl_response_headers(response):
    if request.path.startswith(GATEWAY_PREFIX + "/"):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if response.status_code == 405:
            response.headers["Allow"] = "GET, OPTIONS"
    return response


@endpoints.route(
    "/data/unbl/collections/<collection_id>",
    defaults={"operation": "collection", "item_id": None},
    methods=["GET"],
)
@endpoints.route(
    "/data/unbl/collections/<collection_id>/items",
    defaults={"operation": "items", "item_id": None},
    methods=["GET"],
)
@endpoints.route(
    "/data/unbl/collections/<collection_id>/items/<item_id>",
    defaults={"operation": "item"},
    methods=["GET"],
)
@endpoints.route(
    "/data/unbl/collections/<collection_id>/<path:subpath>",
    defaults={"operation": "proxy", "item_id": None},
    methods=["GET"],
)
@bearer_required()
@require_scope("unbl:read")
def get_unbl_stac(collection_id, operation, item_id, subpath=None):
    """Return STAC metadata; raster assets are downloaded directly from UNBL."""
    if request.method != "GET":
        return error(405, "Only GET is supported")
    started = time.monotonic()
    try:
        if len(request.query_string) > 8192:
            raise UNBLError(400, "Query string is too long")
        payload, content_type = get_stac(
            collection_id, operation, item_id, request.args, subpath
        )
    except UNBLError as exc:
        # Do not log request URLs, upstream bodies, credentials, or signed assets.
        logger.warning(
            "UNBL request failed: status=%s detail=%s", exc.status, exc.detail
        )
        response, status = error(exc.status, exc.detail)
        if exc.retry_after is not None:
            response.headers["Retry-After"] = str(exc.retry_after)
        return response, status
    response = jsonify(payload)
    response.mimetype = content_type
    logger.info(
        "UNBL user=%s collection=%s operation=%s status=200 bytes=%s elapsed_ms=%d",
        current_user.id,
        collection_id,
        operation,
        response.calculate_content_length(),
        (time.monotonic() - started) * 1000,
    )
    return response
