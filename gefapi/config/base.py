from datetime import timedelta
import logging
import os
import tempfile

logger = logging.getLogger(__name__)

_environment_user = os.getenv("API_ENVIRONMENT_USER")
if _environment_user:
    _environment_user = _environment_user.strip().lower()
else:
    _environment_user = "gef@gef.com"


SETTINGS = {
    "logging": {"level": os.getenv("LOG_LEVEL", "INFO")},
    "service": {"port": 3000},
    "environment": {
        "ROLLBAR_SCRIPT_TOKEN": os.getenv("ROLLBAR_SCRIPT_TOKEN")
        or os.getenv("ROLLBAR_SERVER_TOKEN"),
        "GOOGLE_PROJECT_ID": os.getenv("GOOGLE_PROJECT_ID"),
        "GEE_ENDPOINT": os.getenv("GEE_ENDPOINT"),
        "EE_SERVICE_ACCOUNT_JSON": os.getenv("EE_SERVICE_ACCOUNT_JSON"),
        "SPARKPOST_API_KEY": os.getenv("SPARKPOST_API_KEY"),
        "PARAMS_S3_PREFIX": os.getenv("PARAMS_S3_PREFIX"),
        "PARAMS_S3_BUCKET": os.getenv("PARAMS_S3_BUCKET"),
        "CORS_ORIGINS": os.getenv("CORS_ORIGINS"),
        # openEO output bucket – separate from the params bucket so openEO
        # jobs can write GeoTIFF results without commingling with job params.
        "OUTPUT_S3_BUCKET": os.getenv("OUTPUT_S3_BUCKET"),
        "OUTPUT_S3_PREFIX": os.getenv(
            "OUTPUT_S3_PREFIX", "outputs"
        ),  # API configuration required for trends.earth-Environment integration
        "API_ENVIRONMENT_USER": _environment_user,
        "API_ENVIRONMENT_USER_PASSWORD": os.getenv("API_ENVIRONMENT_USER_PASSWORD"),
        # API_URL for execution containers - use internal URL to bypass rate limiting
        "API_URL": os.getenv("API_INTERNAL_URL"),
        # OAuth client credentials for GEE authentication
        "GOOGLE_OAUTH_CLIENT_ID": os.getenv("GOOGLE_OAUTH_CLIENT_ID"),
        "GOOGLE_OAUTH_CLIENT_SECRET": os.getenv("GOOGLE_OAUTH_CLIENT_SECRET"),
        "GOOGLE_OAUTH_TOKEN_URI": os.getenv(
            "GOOGLE_OAUTH_TOKEN_URI", "https://oauth2.googleapis.com/token"
        ),
    },
    # Public API URL for emails (password reset links, etc.)
    # Distinct from SETTINGS["environment"]["API_URL"] (for internal container use)
    "API_PUBLIC_URL": os.getenv("API_PUBLIC_URL"),
    "UNBL": {
        "ENABLED": os.getenv("UNBL_ENABLED", "false").lower() == "true",
        "API_KEY": os.getenv("UNBL_API_KEY"),
        "API_KEY_FILE": os.getenv("UNBL_API_KEY_FILE"),
    },
    "ROLES": ["SUPERADMIN", "ADMIN", "USER"],
    "SQLALCHEMY_DATABASE_URI": os.getenv("DATABASE_URL")
    or (
        "postgresql://"
        + (os.getenv("DATABASE_ENV_POSTGRES_USER") or "postgres")
        + ":"
        + (os.getenv("DATABASE_ENV_POSTGRES_PASSWORD") or "postgres")
        + "@"
        + (os.getenv("DATABASE_PORT_5432_TCP_ADDR") or "localhost")
        + ":"
        + (os.getenv("DATABASE_PORT_5432_TCP_PORT") or "5432")
        + "/"
        + (os.getenv("DATABASE_ENV_POSTGRES_DB") or "postgres")
    ),
    "SECRET_KEY": os.getenv("SECRET_KEY"),
    "SESSION_SECRET_KEY": os.getenv("SESSION_SECRET_KEY"),
    "JWT_SECRET_KEY": os.getenv("JWT_SECRET_KEY") or os.getenv("SECRET_KEY"),
    "EXECUTION_TOKEN_SECRET": os.getenv("EXECUTION_TOKEN_SECRET"),
    "EXECUTION_TOKEN_TTL_SECONDS": int(
        os.getenv("EXECUTION_TOKEN_TTL_SECONDS", "604800")
    ),
    "DOCKER_HOST": os.getenv("DOCKER_HOST"),
    "REGISTRY_URL": os.getenv("REGISTRY_URL"),
    # Orchestrator type: "docker" (Docker Swarm, current) or "k8s" (Kubernetes, future)
    "ORCHESTRATOR": os.getenv("ORCHESTRATOR", "docker"),
    "SCRIPTS_S3_PREFIX": os.getenv("SCRIPTS_S3_PREFIX"),
    "SCRIPTS_S3_BUCKET": os.getenv("SCRIPTS_S3_BUCKET"),
    "PARAMS_S3_PREFIX": os.getenv("PARAMS_S3_PREFIX"),
    "PARAMS_S3_BUCKET": os.getenv("PARAMS_S3_BUCKET"),
    # openEO output bucket – separate from the params bucket.
    "OUTPUT_S3_BUCKET": os.getenv("OUTPUT_S3_BUCKET"),
    "OUTPUT_S3_PREFIX": os.getenv("OUTPUT_S3_PREFIX", "outputs"),
    # Local-raster web maps use a dedicated private bucket and remain disabled
    # until their viewer, public origin, session key, and TiTiler are deployed.
    "PUBLIC_SHARES": {
        "ENABLED": os.getenv("PUBLIC_SHARES_ENABLED", "false").lower() == "true",
        "S3_BUCKET": os.getenv("PUBLIC_SHARES_S3_BUCKET"),
        "S3_PREFIX": os.getenv("PUBLIC_SHARES_S3_PREFIX", "public-shares"),
        "VIEWER_BASE_URL": os.getenv("PUBLIC_SHARES_VIEWER_BASE_URL"),
        "PUBLIC_ORIGIN": os.getenv("PUBLIC_SHARES_PUBLIC_ORIGIN"),
        "TITILER_INTERNAL_URL": os.getenv("PUBLIC_SHARES_TITILER_INTERNAL_URL"),
        "TITILER_LAMBDA_ARN": os.getenv("PUBLIC_SHARES_TITILER_LAMBDA_ARN"),
        "MARTIN_INTERNAL_URL": os.getenv("PUBLIC_SHARES_MARTIN_INTERNAL_URL"),
        "CDN_DISTRIBUTION_ID": os.getenv("PUBLIC_SHARES_CDN_DISTRIBUTION_ID"),
        "SESSION_SECRET": os.getenv("PUBLIC_SHARES_SESSION_SECRET"),
        "MAX_LAYERS": int(os.getenv("PUBLIC_SHARES_MAX_LAYERS", "10")),
        "MAX_FILE_BYTES": int(
            os.getenv("PUBLIC_SHARES_MAX_FILE_BYTES", str(2 * 1024**3))
        ),
        "MAX_SHARE_BYTES": int(
            os.getenv("PUBLIC_SHARES_MAX_SHARE_BYTES", str(2 * 1024**3))
        ),
        "MAX_ACTIVE_SHARES_PER_USER": int(
            os.getenv("PUBLIC_SHARES_MAX_ACTIVE_PER_USER", "10")
        ),
        "MAX_RESERVED_BYTES_PER_USER": int(
            os.getenv("PUBLIC_SHARES_MAX_RESERVED_BYTES_PER_USER", str(2 * 1024**3))
        ),
        "MULTIPART_PART_BYTES": int(
            os.getenv("PUBLIC_SHARES_MULTIPART_PART_BYTES", str(16 * 1024**2))
        ),
        "UPLOAD_URL_TTL_SECONDS": int(
            os.getenv("PUBLIC_SHARES_UPLOAD_URL_TTL_SECONDS", "900")
        ),
        "DRAFT_TTL_SECONDS": int(os.getenv("PUBLIC_SHARES_DRAFT_TTL_SECONDS", "86400")),
        "VIEWER_SESSION_TTL_SECONDS": int(
            os.getenv("PUBLIC_SHARES_VIEWER_SESSION_TTL_SECONDS", "900")
        ),
        "MAX_VIEWER_SESSION_LIFETIME_SECONDS": int(
            os.getenv("PUBLIC_SHARES_MAX_VIEWER_SESSION_LIFETIME_SECONDS", "86400")
        ),
        "MAX_TILE_ZOOM": int(os.getenv("PUBLIC_SHARES_MAX_TILE_ZOOM", "22")),
        "MAX_RASTER_DIMENSION": int(
            os.getenv("PUBLIC_SHARES_MAX_RASTER_DIMENSION", "100000")
        ),
        "MAX_RASTER_PIXELS": int(
            os.getenv("PUBLIC_SHARES_MAX_RASTER_PIXELS", str(250 * 1000**2))
        ),
        "MAX_RASTER_BANDS": int(os.getenv("PUBLIC_SHARES_MAX_RASTER_BANDS", "16")),
    },
    # GCS bucket used for GEE batch export results.  This is the bucket the
    # GEE service agent must have objectCreator access on.
    "GCS_OUTPUT_BUCKET": os.getenv("GCS_OUTPUT_BUCKET", "ldmt"),
    # Default openEO backend URL (per-script override via Script.openeo_backend_url).
    "OPENEO_DEFAULT_BACKEND_URL": os.getenv("OPENEO_DEFAULT_BACKEND_URL"),
    "UPLOAD_FOLDER": os.getenv(
        "UPLOAD_FOLDER", os.path.join(tempfile.gettempdir(), "scripts")
    ),
    "ALLOWED_EXTENSIONS": {"tar.gz"},
    "MAX_RESULTS_SIZE": int(os.getenv("MAX_RESULTS_SIZE", "600000")),  # 600KB default
    # Compression settings
    "ENABLE_REQUEST_COMPRESSION": os.getenv(
        "ENABLE_REQUEST_COMPRESSION", "true"
    ).lower()
    == "true",
    "COMPRESSION_MIN_SIZE": int(os.getenv("COMPRESSION_MIN_SIZE", "1000")),  # 1 KB
    "JWT_ACCESS_TOKEN_EXPIRES": timedelta(seconds=60 * 60 * 1),
    "JWT_REFRESH_TOKEN_EXPIRES": timedelta(days=30),  # 30 days for refresh tokens
    "JWT_ALGORITHM": "HS256",  # Explicit algorithm — never rely on library defaults
    "OIDC_ISSUER": os.getenv("OIDC_ISSUER") or os.getenv("API_PUBLIC_URL"),
    "OIDC_KEY_ID": os.getenv("OIDC_KEY_ID", "trends-api-1"),
    "OIDC_PRIVATE_KEY": os.getenv("OIDC_PRIVATE_KEY"),
    "OIDC_PRIVATE_KEYS": os.getenv("OIDC_PRIVATE_KEYS"),
    "OIDC_ACCESS_TOKEN_SECONDS": int(os.getenv("OIDC_ACCESS_TOKEN_SECONDS", "300")),
    "OIDC_AUTHORIZATION_CODE_SECONDS": int(
        os.getenv("OIDC_AUTHORIZATION_CODE_SECONDS", "300")
    ),
    "OIDC_REFRESH_TOKEN_DAYS": int(os.getenv("OIDC_REFRESH_TOKEN_DAYS", "30")),
    "JWT_TOKEN_LOCATION": ["headers"],
    "JWT_IDENTITY_CLAIM": "sub",  # Standard JWT subject claim for identity
    "JWT_BLOCKLIST_ENABLED": True,  # Enable token blocklist for revocation
    "JWT_BLOCKLIST_TOKEN_CHECKS": ["access"],  # Check access tokens against blocklist
    "TRUSTED_PROXY_COUNT": int(os.getenv("TRUSTED_PROXY_COUNT", "0")),
    "INTERNAL_NETWORKS": [
        net.strip().strip("\"'")  # Remove quotes and whitespace
        for net in os.getenv(
            "INTERNAL_NETWORKS", "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
        ).split(",")
        if net.strip().strip("\"'")  # Only include non-empty networks after cleaning
    ],
    "MAX_DECOMPRESSED_REQUEST_SIZE": int(
        os.getenv("MAX_DECOMPRESSED_REQUEST_SIZE", str(5 * 1024 * 1024))
    ),
    "ENABLE_API_DOCS": os.getenv("ENABLE_API_DOCS", "true").lower() == "true",
    "API_ENVIRONMENT_USER": _environment_user,
    "CELERY_BROKER_URL": os.getenv("REDIS_URL")
    or (
        "redis://"
        + (os.getenv("REDIS_PORT_6379_TCP_ADDR") or "localhost")
        + ":"
        + (os.getenv("REDIS_PORT_6379_TCP_PORT") or "6379")
    ),
    "CELERY_RESULT_BACKEND": os.getenv("REDIS_URL")
    or (
        "redis://"
        + (os.getenv("REDIS_PORT_6379_TCP_ADDR") or "localhost")
        + ":"
        + (os.getenv("REDIS_PORT_6379_TCP_PORT") or "6379")
    ),
    # Celery also expects lowercase versions
    "broker_url": os.getenv("REDIS_URL")
    or (
        "redis://"
        + (os.getenv("REDIS_PORT_6379_TCP_ADDR") or "localhost")
        + ":"
        + (os.getenv("REDIS_PORT_6379_TCP_PORT") or "6379")
    ),
    "result_backend": os.getenv("REDIS_URL")
    or (
        "redis://"
        + (os.getenv("REDIS_PORT_6379_TCP_ADDR") or "localhost")
        + ":"
        + (os.getenv("REDIS_PORT_6379_TCP_PORT") or "6379")
    ),
    # Execution queue configuration
    # Limits concurrent executions per user to prevent API overload.
    # When a user exceeds this limit, new executions are queued (PENDING with
    # queued_at set) and processed FIFO when slots become available.
    # ADMIN and SUPERADMIN users are exempt from this limit.
    "EXECUTION_QUEUE": {
        "ENABLED": os.getenv("EXECUTION_QUEUE_ENABLED", "true").lower() == "true",
        "MAX_CONCURRENT_PER_USER": int(
            os.getenv("MAX_CONCURRENT_EXECUTIONS_PER_USER", "3")
        ),
        "PROCESSOR_INTERVAL_SECONDS": int(os.getenv("QUEUE_PROCESSOR_INTERVAL", "30")),
    },
    # Rate limiting configuration
    # Note: ADMIN and SUPERADMIN users are automatically exempt from all rate limits
    "RATE_LIMITING": {
        "ENABLED": os.getenv("RATE_LIMITING_ENABLED", "true").lower() == "true",
        "STORAGE_URI": os.getenv("RATE_LIMIT_STORAGE_URI") or os.getenv("REDIS_URL"),
        # DEFAULT_LIMITS: Applied automatically to ALL endpoints (global fallback)
        "DEFAULT_LIMITS": [
            s.strip().strip("\"'")
            for s in (
                os.getenv("DEFAULT_LIMITS") or "1000 per hour,100 per minute"
            ).split(",")
            if s.strip().strip("\"'")
        ],
        # API_LIMITS: For specific endpoints needing moderate rate limiting
        # (manual application)
        "API_LIMITS": [
            s.strip().strip("\"'")
            for s in (os.getenv("API_LIMITS") or "100 per hour,20 per minute").split(
                ","
            )
            if s.strip().strip("\"'")
        ],  # API endpoints
        "AUTH_LIMITS": [
            s.strip().strip("\"'")
            for s in (os.getenv("AUTH_LIMITS") or "60 per minute,600 per hour").split(
                ","
            )
            if s.strip().strip("\"'")
        ],  # Stricter for auth - can reduce once refresh tokens are widely used
        "PASSWORD_RESET_LIMITS": [
            s.strip().strip("\"'")
            for s in (
                os.getenv("PASSWORD_RESET_LIMITS") or "3 per hour,1 per minute"
            ).split(",")
            if s.strip().strip("\"'")
        ],  # Very strict for password reset
        # Setting a password with an emailed token (also completes signup).
        # Higher than PASSWORD_RESET_LIMITS so workshops behind one NAT IP
        # are not blocked; the random single-use token prevents brute force.
        "PASSWORD_SET_LIMITS": [
            s.strip().strip("\"'")
            for s in (
                os.getenv("PASSWORD_SET_LIMITS") or "200 per hour,30 per minute"
            ).split(",")
            if s.strip().strip("\"'")
        ],
        "USER_CREATION_LIMITS": [
            s.strip().strip("\"'")
            for s in (os.getenv("USER_CREATION_LIMITS") or "100 per hour").split(",")
            if s.strip().strip("\"'")
        ],  # User registration limits
        "EXECUTION_RUN_LIMITS": [
            s.strip().strip("\"'")
            for s in (
                os.getenv("EXECUTION_RUN_LIMITS") or "10 per minute,40 per hour"
            ).split(",")
            if s.strip().strip("\"'")
        ],  # Script execution limits
    },
    # Testing configuration for rate limiting
    "TESTING_RATE_LIMITING": {
        "BYPASS_FOR_TESTING": os.getenv(
            "BYPASS_RATE_LIMITING_IN_TESTS", "false"
        ).lower()
        == "true",
        "RESET_BETWEEN_TESTS": os.getenv(
            "RESET_RATE_LIMITS_BETWEEN_TESTS", "true"
        ).lower()
        == "true",
    },
    # GEE terms enforcement: when enabled, users must accept GEE terms
    # before running scripts that use Google Earth Engine
    "GEE_TERMS_ENFORCEMENT_ENABLED": os.getenv(
        "GEE_TERMS_ENFORCEMENT_ENABLED", "false"
    ).lower()
    == "true",
    # Bulk Email configuration
    # BULK_EMAIL_APPROVED_SENDERS: comma-separated superadmin emails
    # allowed to send bulk emails. Empty = all superadmins may send.
    "BULK_EMAIL_APPROVED_SENDERS": [
        e.strip().lower()
        for e in os.getenv("BULK_EMAIL_APPROVED_SENDERS", "").split(",")
        if e.strip()
    ],
    # BULK_EMAIL_MAX_RECIPIENTS: threshold above which 2FA (OTP) is required
    "BULK_EMAIL_MAX_RECIPIENTS": int(os.getenv("BULK_EMAIL_MAX_RECIPIENTS", "50")),
    # BULK_EMAIL_FROM_EMAIL: SparkPost from_email address for bulk email sends
    "BULK_EMAIL_FROM_EMAIL": os.getenv("BULK_EMAIL_FROM_EMAIL", "noreply@trends.earth"),
    # API_UI_URL: Base URL of the API UI (used for generating unsubscribe links)
    "API_UI_URL": os.getenv("API_UI_URL", "https://api.trends.earth"),
    # UNSUBSCRIBE_JWT_SECRET: separate JWT secret for unsubscribe tokens.
    # When set, rotating the main JWT_SECRET_KEY does not invalidate outstanding
    # unsubscribe links.  Falls back to JWT_SECRET_KEY when not configured.
    "UNSUBSCRIBE_JWT_SECRET": os.getenv("UNSUBSCRIBE_JWT_SECRET"),
    # UNSUBSCRIBE_TOKEN_EXPIRY_DAYS: How long unsubscribe JWT tokens remain valid.
    # 180 days balances usability (emails/links can sit unread for a while)
    # against the risk of a leaked link being used to silently unsubscribe someone.
    "UNSUBSCRIBE_TOKEN_EXPIRY_DAYS": int(
        os.getenv("UNSUBSCRIBE_TOKEN_EXPIRY_DAYS", "180")
    ),
    # Overlap each hourly suppression sync so delayed SparkPost records are
    # picked up safely. Preference updates are idempotent.
    "SPARKPOST_SUPPRESSION_LOOKBACK_HOURS": int(
        os.getenv("SPARKPOST_SUPPRESSION_LOOKBACK_HOURS", "24")
    ),
}


def _add_aws_env_var(variable):
    if "environment" not in SETTINGS:
        SETTINGS["environment"] = {}

    SETTINGS["environment"][variable] = os.getenv(variable)


if os.getenv("AWS_ACCESS_KEY_ID"):
    _add_aws_env_var("AWS_ACCESS_KEY_ID")
if os.getenv("AWS_SECRET_ACCESS_KEY"):
    _add_aws_env_var("AWS_SECRET_ACCESS_KEY")
if os.getenv("AWS_DEFAULT_REGION"):
    _add_aws_env_var("AWS_DEFAULT_REGION")

# Check for email configuration
if not os.getenv("SPARKPOST_API_KEY"):
    logger.warning(
        "SPARKPOST_API_KEY is not set. Email functionality will be disabled. "
        "Set SPARKPOST_API_KEY environment variable to enable email notifications."
    )
elif not SETTINGS.get("BULK_EMAIL_APPROVED_SENDERS"):
    raise RuntimeError(
        "BULK_EMAIL_APPROVED_SENDERS must be set when SPARKPOST_API_KEY is "
        "configured. Set it to a comma-separated list of superadmin email "
        "addresses authorised to send bulk emails "
        "(e.g. 'admin@example.com,ops@example.com'). "
        "This prevents any superadmin from triggering bulk email sends via SparkPost."
    )
