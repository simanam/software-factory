---
name: railway-logs
kind: cli
requires: railway CLI (logged in, project linked)
---
# Railway logs

## Fetch (read-only)
```bash
railway logs --service <service> --lines 500
```
The service name is the argument after the source name (`/factory intake railway-logs docket-api`). If none is given, ask which service. Never run `railway up`, `redeploy`, `variables` or anything that changes a service.

Keep only lines at warn or error level, or lines carrying an exception or a 5xx status.

## Fingerprint
`railway|<service>|<the message with ids, numbers, timestamps, UUIDs and paths normalised>`

## Notes for the triager
One error usually logs several lines. Group them, and count occurrences per fingerprint.
