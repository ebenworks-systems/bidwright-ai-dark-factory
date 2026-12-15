# Stage ledger: exposure, stage 2

Spec: starfield-buildathon-2026/challenges/exposure/spec/stage-2.md (read at stage start, 2026-12-16 02:05 +09:00)
Stage folder: stage-2/ (copy of stage-1/ at 2026-12-16 02:05, nested .git removed; stage-1/ unchanged)
Stage 1: complete and final per the job; stage-1/ not modified.

## Assumptions
- Stage 2 is the full surface of stage-2.md, widening stage-1 (§1-§14 with ecosystems). Stage-1 behaviour stays unless stage-2.md changes it.
- Ecosystem-less records are `plain` (per spec).
- Dashboard is served by the service itself; no external assets.

## Work items (dependency order)
1. Ecosystems: ecosystem field on release, advisory, scan packages, deployment packages, exposure, upgrade, and the `ecosystem` query on GET /exposures; 422 for unknown ecosystem; per-ecosystem version validation (plain, wren, heron, crane) and version comparison, with "same version" used by all version rules; 64-character limit.
2. Yanks: POST /yanks (409 unknown_release, 409 already_yanked, Idempotency-Key); plan selection excludes yanked releases.
3. Freezes: POST /freezes (404 not_found, 201 body, Idempotency-Key); plan selection excludes frozen days.
4. Plans: slot counting per the "Plans" section (wren/heron/crane same package+version share one slot; plain upgrades each take a slot).
5. Import of a stage-1 export into stage-2 (POST /_test/import accepts it; replays of pre-export responses unchanged).
6. Dashboard: GET /dashboard, data-testids as in the table, no token needed for the page; token-gated fleet reads via the browser.
7. Starting policy with ecosystems, slots, freezes and yanks.

## Stage status
| Stage | Status | Started | Ended | Commit | Evidence |
|---|---|---|---|---|---|
| 2 | building | 2026-12-16 02:05 +09:00 | | | item 1 next |

## Log
- 02:05 planner: stage-2/ created from stage-1/ (nested .git removed). Work item 1 to be handed to builder with the full stage specification pasted.
