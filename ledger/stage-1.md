# Stage ledger: exposure, stage 1

Spec: starfield-buildathon-2026/challenges/exposure/spec/stage-1.md (read at stage start, 2026-12-15 05:02 +09:00)
Stage folder: stage-1/ (new, empty start)

## Assumptions
- The result repository's existing tooling folders (mandates, operator, tests, tools) are not part of the stage. Stage 1 folder is self-contained.
- Storage is unrestricted; the service persists state to a file in the stage's data directory so it survives a container restart.
- Stage 1 is the full HTTP surface of §1-§14 of the spec, since the spec defines one stage.

## Work items (dependency order)
1. Skeleton: HTTP server, GET /health, error envelope, Bearer auth for caller roles, POST /_test/reset, persistence file, Dockerfile, RUN.md.
2. Tokens (POST /tokens), releases (POST /releases), advisories (POST/GET /advisories, POST /advisories/{id}/exploited), days (stale_time), Idempotency-Key handling (§12).
3. Deployments: scans (POST /deployments/{id}/scans), GET /deployments/{id}, changes (POST /deployments/{id}/changes).
4. Exposures (GET /exposures with paging and filters) and summary (GET /summary) with weights.
5. Plans (POST /plans) with the §14 policy and per-day uniqueness; upgrade rules of §1 rules 3-4.
6. State transfer: GET /_test/export and POST /_test/import (§13), and the restart-durability check.

## Stage status
| Stage | Status | Started | Ended | Commit | Evidence |
|---|---|---|---|---|---|
| 1 | item 1 passed; item 2 committed, checking (2 of 6 committed) | 2026-12-15 05:02 +09:00 | | 05f99d5 (item 1); c274ffc (item 2, checking) | item 1: checker verified on 05f99d5. item 2: builder reports build, auth 401/403, idempotency incl. restart, stale_time 409; checker run pending |

## Log
- checker: stage 1 on 923894a is FAIL (shipped harness 1 passed, 7 failed; all 404 for items 2-4 routes; own item-1 checks 5/5). Expected at item 1; stage 1 is not passed.
- checker: own item-1 checks on 923894a 5/5 (health, reset 422 with no state change, 404 envelope, restart keeps state). Not verified: 401 path (no protected route yet). Not run: --mode isolated.
- checker: item 1 verified on 05f99d5 (docker build, /health 200, reset 204/422 with state unchanged, restart keeps state). Shipped harness on 05f99d5: 1 passed, 7 failed, all 404 for routes of items 2-4 (s1-chk1). Stage 1 not passed.
- 401 path still not exercised over HTTP; it will be checked with the item 2 routes.
- 05:02 hand-off item 1 sent with an empty spec (shell expansion error); corrected hand-off with full spec sent the same minute. Builder used the corrected one.
- 05:04 builder committed item 1 as 923894a; checker to run harness.
- builder re-committed item 1 as 05f99d5 (RUN.md state-layout section only); re-handed to checker on 05f99d5.
- 05:58 builder committed item 2 as c274ffc (stage-1/server.py only); handed to checker. Item 3 not yet sent.
- 21:00 planner decision (answers builder 6d174baa): option (a). Do not recreate stage-1/ (would delete checker-verified 923894a, 05f99d5). Item 2 (c274ffc) must be checker-verified before item 3 goes out. Stage 1 stays building.
