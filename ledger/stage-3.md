# Stage ledger: exposure, stage 3

Spec: starfield-buildathon-2026/challenges/exposure/spec/stage-3.md (read at stage start, 2026-12-16 03:50 +09:00)
Stage folder: stage-3/ (copy of stage-2/ at 2026-12-16 03:50, nested .git removed; stage-2/ unchanged)
Stage 2: complete and final at ca76a11; stage-2/ not modified.

## Assumptions
- Stage 3 is the full surface of stage-3.md, widening stage-2 (and stage-1 §1-§14). Stage-2 behaviour stays unless stage-3.md changes it.
- Releases without `requires` show `"requires": []`.
- Rule 4 of Plans: a plan with fewer slots than available is valid only when no set of upgrades of one deployment (addable together under rule 3) would close an open exposure.

## Work items (dependency order)
1. Requires: `requires` on release create/read (up to 10, other package same ecosystem, at most once per release, range as in §3/Versions, 422 validation_failed otherwise); `requires` shown on release records, `[]` when none.
2. Via: top-level packages per deployment and `via` on every exposure (GET /exposures and deployment-level computation), with requirement-holds logic.
3. Plans: rule 3 (requirements of upgraded packages hold after the deployment's upgrades together) and rule 4 (fewer-than-slots only when no set of one deployment's upgrades would close an open exposure); version chosen is oldest closing and rule-3-allowed.
4. Reading the past: `as_of` on GET /exposures, GET /summary and GET /deployments/{id}, 422 validation_failed outside 0..highest day and checked after limit/after.
5. Import: POST /_test/import accepts a stage-2 export (releases require nothing, keeps ecosystems, quarter continues, pre-export responses replayed, as_of >= highest exported day).
6. Starting policy: policy of §14 with the stage-3 change (upgrade added only when rule 3 allows; walk again; when a walk adds nothing, add the fewest-upgrade closing set for the first closable exposure; stop when none).
7. Release item: the releaser runs the strictest check on stage-3/ and reports the claimed-stage line.

## Stage status
| Stage | Status | Started | Ended | Commit | Evidence |
|---|---|---|---|---|---|
| 3 | passed: release on 58bcc21 (tree at 7c2785d): claimed stage 3 (isolated harness s3-release, report.json claimed_stage 3, highest_contiguous 3); stage 3 6 of 6 | 2026-12-16 03:50 +09:00 | | 7994d38 (item 1) | item 1 PASS on 7994d38: checker's 24 own checks (checks/s3-checker-own/check_requires.py, run1.txt); harness s3-01-1797361250 stage 1 pass, stage 2 pass, stage 3 4 failed (via and as_of, later items) |

## Log
- 03:50 planner: stage-3/ created from stage-2/ (nested .git removed). Ledger written. Item 1 to builder next.
- 03:57 builder: item 1 committed as 7994d38 (stage-3/ only). Builder's checks: requires echoed on POST, [] when omitted, 11 entries / duplicate / own package / bad version / missing range / unknown field all 422. Range with introduced at or above fixed was 422 in an earlier run, not re-run in the final script.
- planner: builder asked for a GET of a single release. stage-1 spec defines no GET for releases (only POST /releases returning 201 {"release": ...}), so the POST response is the release record. No GET route is added. My item 1 message asked for a GET check in error; the checker checks the POST response only. Item 1 at 7994d38 to checker for verdict, including introduced at or above fixed as 422.
- 04:0x checker: item 1 PASS on 7994d38 for the requires behaviour (24 own checks, clean archive). Harness stage 3 fails only on via and as_of (items 2 and 4). Item 1 accepted.
- planner: item 2 (via, top-level packages) is the next hand-off to builder, on top of 7994d38.
- 04:1x builder: item 2 (via) committed as 33dd8d8 on 7994d38 (stage-3/server.py only). Builder's checks: spec example ["api","worker"], lone top-level, chain gives root, cycle gives [], edge to a package not run ignored. Harness not run.
- planner: item 2 at 33dd8d8 (tip) sent to checker for verdict (status checking). Item 3 (plans, rules 3 and 4) waits.
- 04:2x checker: item 2 (via) at 33dd8d8: via test PASS, checker's 6 own via checks PASS, stage-2 harness PASS. Harness stage 3 fails test_a_small_quarter_with_requirements_adds_up: plan upgrades libz to 1.2.0 while api 1.0.0 requires libz in [1.0.0, 1.2.0), breaking api's requirement. That is rule 3 of Plans (item 3), not via. Item 2 accepted on the via behaviour.
- planner: item 3 (plans: rule 3 requirements hold after the deployment's upgrades together; rule 4 replaced) is the next hand-off to builder. Its must-pass includes test_a_small_quarter_with_requirements_adds_up. Item 4 (as_of) tests remain open.
- 04:4x builder: item 3 (plans) committed as 4336e41 on 33dd8d8 (stage-3/server.py only). choose_upgrades checks rule 3 per candidate; greedy walk then fewest-upgrade closing set. Builder's checks: spec example 3 slots gives api 2.0.0, libz 1.1.0, worker 2.0.0; breaking libz upgrade gives empty plan; 2 slots gives empty plan. Harness not run.
- planner: item 3 at 4336e41 (tip) to checker. Builder noted it could not find stage-1 rules 3 and 4 text; they are in challenges/exposure/spec/stage-1.md §1 items 3 and 4, which the planner pointed to in the hand-off.
- 05:0x checker: item 3 (plans) at 4336e41 PASS on plan behaviour. Must-pass test_a_small_quarter now fails only at as_of (item 4). Checker's 6 own plan checks PASS (run2.txt, s3-03-checker-own). Harness s3-03-1797362399: stage 1 pass, stage 2 pass, stage 3 3 failed and 3 passed (failures: test_exposures_can_be_read_as_they_stood, test_a_deployment_can_be_read_as_it_stood, small quarter at as_of). Item 3 accepted.
- planner: item 4 (reading the past, as_of) is the next hand-off to builder.
- 05:2x builder: item 4 (as_of) committed as c4ccebc on 4336e41 (stage-3/server.py only). Per-day snapshot saved on each write; as_of swaps in that day's snapshot on the three read routes; exploited now exploited_day <= day. Builder's checks: as_of 0 empty; exposure day 5 absent at 3 and 4, present at 5; exploited flips at 6; 422 for 999, -1, x and limit 0; deployment last_scan_day null before scan. Harness not run. Caveat from builder: history in state.json grows per day; import (item 5) not touched, so imported state has no history until new requests.
- planner: item 4 at c4ccebc (tip) to checker. Item 5 (import) and items 6 and 7 wait.
- 05:3x checker: item 4 (as_of) at c4ccebc PASS. Shipped harness s3-04-1797362815: stage 1 pass, stage 2 pass, stage 3 pass (6 passed), stage 4 fail (expected, later stage). Must-pass tests all pass. Checker's 21 own as_of checks pass (run3.txt). Item 4 accepted. Stage-3 gate passes at harness level.
- planner: items 5 (import of a stage-2 export) and 6 (starting policy) are not built yet. Correction: no hand-off for them was sent before this entry. Item 5 is the next hand-off to builder on c4ccebc; item 6 follows its verdict; item 7 is the release item.
- 05:4x builder: item 5 (import) committed as 8915990 on c4ccebc (stage-3/server.py only). Stage-2 export normalised: releases get requires []; highest recorded day is an as_of floor (earlier = 422); idempotency store imported unchanged. Builder's checks with a real stage-2 export: import 204, summary day 4, exploited true, as_of 3 gives 422, as_of 4 works, pre-export idempotent replays identical, requires []. Harness not run.
- planner: item 5 at 8915990 (tip) to checker. Item 6 (starting policy) follows the verdict; item 7 is the release item.
- 05:5x checker: item 5 (import) at 8915990 PASS. Shipped harness s3-05-1797363157: stage 1 pass, stage 2 pass, stage 3 pass (6 passed), stage 4 fail (expected, later stage). Checker's 15 own import checks pass (run3.txt, stage-2 export imported into stage-3). Item 5 accepted.
- planner: item 6 (starting policy, stage-3 "A starting policy") is the next hand-off to builder on 8915990. Item 7 (release) after its verdict.
- 06:0x builder: item 6 committed as 900f6d1 on 8915990, but walk order is list order, not §14 weight order. Planner error: my hand-off called the list 'the stage-2 order'; stage-1 §14 (challenges/exposure/spec/stage-1.md line 301) ranks by weight on the day, ties by lower deployment_id then lower advisory_id. Item 6 not sent to checker. Returned to builder for a fix on 900f6d1 (weight order restored, rule 3 and fewest-set kept). The builder's caveat that the spec text could not be found is resolved by this path.
- 06:1x builder: item 6 recommitted as 58bcc21 on 900f6d1 (stage-3/server.py only). Exposures ranked by plan weight on the plan's day, ties lower deployment_id then lower advisory_id; rule 3 per candidate, oldest closing version, skip, re-walk, fewest-set step on the ranked list. Builder's checks: weight order (heavier d2 before lighter d1), tie d1 first, skip, fewest set, item 3 plan checks. Harness not run. Sent to checker next.
- 06:2x checker: item 6 (starting policy) at 58bcc21 PASS. Shipped harness s3-06-1797363502: stage 1 pass, stage 2 pass, stage 3 pass (6 passed), stage 4 fail (expected, later stage). Checker's 9 own policy checks pass (run2.txt). Item 6 accepted.
- planner: item 7 (release) to releaser: strict check `python -m harness run --track exposure --repo <result> --stage 3 --mode isolated --out <fresh>` (docs/participant-guide.md line 387). Stage passes only when releaser quotes the claimed-stage line.
- 06:3x releaser: release report on 58bcc21 (source tip 7c2785d). Strict isolated harness run into checks/s3-release: claimed stage 3, highest contiguous 3; stage 1 8 of 8, stage 2 12 of 12, stage 3 6 of 6, stage 4 fail (overshoot, not claimed). Image built (about 4 s); manual container with --network none answered /health ok under 1 s. No secrets in image or tree; no product code changed. Stage 3 release: PASS on the claimed-stage line.
- planner: stage 3 passed (checker item 1 to 6 PASS, releaser claimed-stage 3). Closing message to room next.
- planner note (after closing): the releaser confirms the stage tests ran in the harness's own isolated containers, not against the hand-started container (which only answered /health). The closing message reported /health only, so no overclaim. The shipped isolated harness is the stage-test evidence; a container run against the service's own stage tests is not on record.
