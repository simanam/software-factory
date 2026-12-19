---
name: paste
kind: paste
requires: nothing
---
# Paste

For anything the human copies in: a stack trace, a log excerpt, a browser console, a user's complaint, a screenshot's text.

## Fetch
The raw content is the text after `/factory intake paste`, or what the human pastes when asked. Write it as-is to the raw file with `COVERAGE: read 1`. Do not clean it up first; the triager redacts.

## Fingerprint
`paste|<error class or first stable line of the message, with numbers, ids, timestamps and paths normalised>`

## Notes for the triager
Pasted text often mixes several problems and some noise. Split it into one candidate per distinct problem.
