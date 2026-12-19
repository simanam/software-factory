---
name: github-issues
kind: cli
requires: gh (authenticated)
---
# GitHub issues

## Fetch (read-only)
```bash
gh issue list --state open --label bug --limit 30 --json number,title,body,labels,createdAt,updatedAt,url,comments
```
Arguments after the source name replace `--label bug` (for example `/factory intake github-issues --label needs-triage`).
Never comment on, label or close an issue from intake.

## Fingerprint
`github|<issue number>`

## Notes for the triager
The issue is the canonical record: file a backlog item that links to it rather than copying its whole body.
