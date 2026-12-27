# Postmortem: Metrics API outage on 3 March 2026

Status: final. Severity: 1. Author: Tomas Ferreira, platform team.

## Summary

From 14:12 to 14:59 UTC on 3 March 2026, the Metrics API returned errors for 47
minutes. About 38% of requests failed with HTTP 503, and webhook deliveries were
delayed by up to two hours. No data was lost: ingest clients retried, and every
buffered point was written once the API recovered.

## Root cause

The TLS certificate on the internal load balancer in front of the query service
expired at 14:12. The certificate had been issued by hand in 2025, outside the
automated renewal system, so no renewal or expiry alert existed for it.

## Timeline (UTC)

- 14:12 The certificate expires; health checks between the gateway and the query
  service start failing.
- 14:16 Synthetic checks page the on-call engineer, Priya Raman.
- 14:31 Priya identifies the expired certificate and declares a severity-1
  incident, acting as incident commander.
- 14:48 A new certificate is issued and deployed to the load balancer.
- 14:59 Error rates return to normal. The webhook backlog clears by 16:50.

## What went well

Synthetic checks detected the outage within four minutes. Clients that honored
the Retry-After header recovered on their own.

## What went wrong

The certificate was invisible to monitoring. The runbook for the load balancer
still described the 2024 setup, which cost about ten minutes.

## Action items

1. Move every internal certificate to automated renewal (owner: platform team,
   due 31 March 2026).
2. Alert 21 days before any certificate expires (owner: Priya Raman).
3. Rewrite the load balancer runbook (owner: Tomas Ferreira).
