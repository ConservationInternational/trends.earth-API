from flask import Blueprint, jsonify

# GENERIC Error


def error(status=400, detail="Bad Request"):
    return jsonify({"status": status, "detail": detail}), status


endpoints = Blueprint("endpoints", __name__)
import gefapi.routes.api.v1.account_profile  # noqa: E402
import gefapi.routes.api.v1.admin  # noqa: E402
import gefapi.routes.api.v1.app_access  # noqa: E402
import gefapi.routes.api.v1.app_users  # noqa: E402
import gefapi.routes.api.v1.boundaries  # noqa: E402
import gefapi.routes.api.v1.bulk_email  # noqa: E402
import gefapi.routes.api.v1.executions  # noqa: E402
import gefapi.routes.api.v1.gee_credentials  # noqa: E402
import gefapi.routes.api.v1.google_groups  # noqa: E402
import gefapi.routes.api.v1.monitoring  # noqa: E402
import gefapi.routes.api.v1.news  # noqa: E402
import gefapi.routes.api.v1.oauth2  # noqa: E402
import gefapi.routes.api.v1.openeo_credentials  # noqa: E402
import gefapi.routes.api.v1.public_shares  # noqa: E402
import gefapi.routes.api.v1.script_access  # noqa: E402
import gefapi.routes.api.v1.scripts  # noqa: E402
import gefapi.routes.api.v1.stats  # noqa: E402
import gefapi.routes.api.v1.unbl  # noqa: E402
import gefapi.routes.api.v1.unsubscribe  # noqa: E402
import gefapi.routes.api.v1.users  # noqa: E402, F401
