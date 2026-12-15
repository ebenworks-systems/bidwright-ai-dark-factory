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
| 2 | passed (items 1 to 7 PASS; highest commit ca76a11) | 2026-12-16 02:05 +09:00 | | f98f40e (item 1) | item 1 PASS on f98f40e, harness s2-01 8 of 12 (remaining failures are later items) |

## Log
- 02:05 planner: stage-2/ created from stage-1/ (nested .git removed). Work item 1 to be handed to builder with the full stage specification pasted.
- 02:11 builder: item 1 (ecosystems) committed as f98f40e (stage-2/ only: server.py, Dockerfile, RUN.md, .gitignore). Builder's own checks: health, plain path, wren/heron/crane accept and keep ecosystem, 422s, ordering examples, GET /exposures ecosystem filter. Harness not run by builder.
- 02:12 planner: item 1 at f98f40e to checker for verdict (status checking). Items 2 to 7 wait.
- 02:2x checker: item 1 PASS on f98f40e (clean archive). Shipped harness s2-01: 8 passed, 4 failed (yanks 404, freezes 404, dashboard, plan slot sharing; all later items). Checker's own item-1 checks 34 passed, 1 skipped; kept at /tmp/opencode/s2-checks, not committed. Item 1 accepted.
- planner: item 2 (yanks, POST /yanks, plan excludes yanked releases) handed to builder with the Yanked releases section and the Versions rules pasted. Idempotency-Key handling to mirror the existing stage-2/server.py routes rather than reopening the stage-1 specification.
- 02:3x builder: item 2 (yanks) committed as 12b6379 (stage-2/server.py only). Builder's own checks: heron 2.0.0 names 2.0; repeat 409 already_yanked; idempotent replay; 409 unknown_release; 422 unknown ecosystem; plan skips yanked 2.0 and chooses 2.1; scan may report yanked release. Harness not run by builder. Awaiting checker verdict on 12b6379.
- 02:4x checker: item 2 PASS on 12b6379 (clean archive). Shipped harness s2-02: 9 passed, 3 failed (slot-sharing plan check, freezes 404, dashboard; later items). Checker's own checks 81 passed, 1 skipped. Item 2 accepted.
- planner: item 3 (freezes, POST /freezes and frozen days in plans) handed to builder with the Freezes section and the Plans rule pasted.
- 02:5x builder: item 3 (freezes) committed as 18fb1a5 (stage-2/server.py only). Builder's own checks: 201 body; idempotent replay; 422 bad day ordering; 404 other team and unknown deployment; ops 201; plan day 13 skips d1 and keeps d2; day 16 includes d1 again. Harness not run by builder. Awaiting checker verdict on 18fb1a5.
- 02:5x checker: item 3 PASS on 18fb1a5 (clean archive). Shipped harness s2-03: 10 passed, 2 failed (plan slot sharing, dashboard; later items). Checker's own checks 95 passed, 1 skipped. Item 3 accepted.
- planner: item 4 (plan slot counting) handed to builder with the Plans section pasted.
- 03:0x builder: item 4 (slot counting) committed as 913d63e (stage-2/server.py only). Builder's own in-process checks for slots 5, 2, 1, 0; yank, freeze and ecosystem 422 regressions. Harness not run. Open question answered by planner: at slots 2, heron 2.0 (one slot) and heron 2.1 (second slot) both fit; the item 4 hand-off line that excluded 2.1 was wrong. No code change. Awaiting checker verdict on 913d63e.
- 03:1x checker: item 4 FAIL on 913d63e. Shipped harness s2-04: 11 passed, 1 failed (dashboard, later item). Slot fixture: at slots 1 and 2 plan picks heron 2.1 on d1-d4 instead of heron 2.0 on d1-d3 (and 2.1 on d4 at slots 2). Cause: choose_upgrades picks by weight before version; spec picks the oldest released version that closes the exposure. Sent back to builder for a fix.
- 03:1x builder: item 4 fix committed as a793956 (stage-2/server.py only): choose_upgrades picks the oldest non-yanked closing release per deployment; weight only orders candidates. Builder's checks on the checker fixture: slots 1, 2, 3, 5 as expected; yank, freeze, ecosystem regressions. Harness not run. Awaiting checker verdict on a793956.
- 03:2x checker: item 4 PASS on a793956 (clean archive). Harness s2-04c: 11 passed, 1 failed (dashboard, later item). Checker's checks 98 passed, 1 skipped, covering the slot fixture and items 1-3 regressions. Item 4 accepted.
- planner: item 5 (starting policy, POST /plans with the exposure policy and no yanked release) to be handed to builder next.
- 03:4x checker: item 5 PASS on 52e3765 (server.py identical to a793956). Harness s2-05: 11 passed, 1 failed (dashboard, later item). Checker's checks 101 passed, 1 skipped. Item 5 accepted.
- planner: item 6 (dashboard) is the next hand-off to builder.
- 03:5x checker: item 6 PASS on c1a5a11 (on c3274bc). Harness s2-06: 12 passed, 0 failed. Checker's checks 106 passed, 1 skipped, in a real browser. Item 6 accepted.
- planner: item 7 (stage-1 state import, /_test/import) is the next hand-off to builder.
- 04:0x checker: item 7 PASS on ca76a11 (on 8fa60c1). Harness s2-07: 12 passed, 0 failed. Checker's checks 109 passed, 1 skipped. Item 7 accepted. Checker's first attempt failed on its own fixtures, not the server.
- planner: stage 2 items 1 to 7 all PASS. Stage 2 passed at ca76a11.
