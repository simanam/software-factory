---
name: sentry
kind: http | mcp
requires: env SENTRY_AUTH_TOKEN, SENTRY_ORG, SENTRY_PROJECT (or a Sentry MCP server)
---
# Sentry

## Fetch (read-only)
If a Sentry MCP tool is available, use its issue search for unresolved issues in the project, last 24h (or since the last intake), sorted by frequency, at most 25.

Otherwise:
```bash
curl -sS -H "Authorization: Bearer $SENTRY_AUTH_TOKEN" \
  "https://sentry.io/api/0/projects/$SENTRY_ORG/$SENTRY_PROJECT/issues/?query=is:unresolved&statsPeriod=24h&sort=freq&limit=25"
```
For the top issues, fetch the latest event for its stack trace:
`https://sentry.io/api/0/issues/<issue_id>/events/latest/`

Never call an endpoint that changes an issue (resolve, assign, ignore, delete).
If a request fails or the variables are unset, write `COVERAGE: unavailable` and the error.

## Fingerprint
`sentry|<issue id>`

## Notes for the triager
`count`, `userCount`, `firstSeen`, `lastSeen` and `culprit` matter most. The in-app frames (`inApp: true`) point at our code. An issue whose `lastSeen` is before the commit that touched its culprit may already be fixed.
