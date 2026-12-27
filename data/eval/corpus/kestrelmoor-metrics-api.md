# Kestrelmoor Metrics API: Reference (v3)

The Metrics API lets customers push time-series data and query aggregates. The
base URL is https://api.kestrelmoor.example/v3.

## Authentication

Every request carries an API key in the X-Kestrel-Key header. Keys are created
in the dashboard under Settings, then API access. A key can be scoped read-only
or read-write; read-only keys cannot call the ingest endpoints. Keys never
expire, but an organization admin can revoke one at any time, and a revoked key
fails with 401 within 60 seconds.

## Rate limits

Each key may make 600 requests per minute, with bursts of up to 100 requests in
a single second. A request over the limit fails with HTTP 429 and a Retry-After
header giving the number of seconds to wait. The ingest endpoint has its own
limit of 10,000 data points per request.

## Pagination

List endpoints use cursor pagination. A response includes next_cursor when more
results exist; pass it back as the cursor parameter to get the next page. The
default page size is 100 items and the maximum is 1,000.

## Errors

Errors return a JSON body with code, message and request_id. Quote the
request_id when contacting support. A 422 response means the payload was valid
JSON but failed validation, for example a timestamp more than five minutes in
the future.

## Webhooks

Alert webhooks are signed with HMAC-SHA256. The signature arrives in the
X-Kestrel-Signature header, computed over the raw request body with the
webhook's signing secret. Reject any delivery whose X-Kestrel-Timestamp is more
than five minutes old, to prevent replays. Failed deliveries are retried up to
8 times over 24 hours with exponential backoff.

## Data retention

Raw data points are kept for 13 months. Hourly rollups are kept for 5 years.
Deleting a metric removes its raw points immediately and its rollups within 24
hours.
