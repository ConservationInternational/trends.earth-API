# UN Biodiversity Lab gateway

The API provides authenticated, read-only STAC metadata access to UNBL. The UNBL
API key stays on the server. Clients download raster assets directly from the
signed Azure URLs in the returned STAC documents.

## Endpoints and authorization

All paths below start with `/api/v1/data/unbl`:

```text
GET /collections/{collection_id}
GET /collections/{collection_id}/items
GET /collections/{collection_id}/items/{item_id}
GET /collections/{collection_id}/{path}
```

The final route forwards GET requests for any safe relative path beneath an
allowed collection, including paths not explicitly implemented by the gateway.
Responses are limited to JSON, GeoJSON, and JSON Schema media types; binary
assets remain direct downloads. Only the verified item-list query parameters
below are forwarded. Other query parameters are rejected.

Only these collection IDs are supported:

- `iceed-weplan-forests`
- `naturemap-areas-global-significance-for-restoration`
- `usgs-world-terrestrial-ecosystems`

Send a Trends.Earth access token as `Authorization: Bearer <access-token>`.
Existing active users can use their normal tokens.

Only GET is forwarded. HEAD returns 405; OPTIONS answers locally for CORS.
Other methods return 405 on known routes, and unsupported collections or unsafe
path segments return 404.

Responses preserve the upstream JSON media type and are returned without a
`data` envelope. Supported internal links beneath allowed collections point
back to the configured public API origin; unsupported internal navigation is
omitted. External license/attribution links and signed asset URLs are not
changed.

### Item-list query parameters

| Parameter | Contract |
| --- | --- |
| `limit` | Integer 1-100; default 100 |
| `bbox` | Four finite longitude/latitude coordinates: west,south,east,north; antimeridian crossing is allowed |
| `datetime` | ISO datetime or interval with `/`; either interval endpoint can be `..` |

Unknown/repeated parameters and invalid values return 400. Queries are bounded
to 8 KiB and individual values to 4 KiB. Collection/item detail routes accept no
query parameters. No cursor parameter is enabled: live responses checked so far
have not included a `next` link, and no real cursor value has been verified.

Metadata responses use `Cache-Control: private, no-store`. Signed URLs may be
shared until expiry and downloaded files can be redistributed; authentication
does not provide downstream DRM. Respect each dataset's attribution and license.
