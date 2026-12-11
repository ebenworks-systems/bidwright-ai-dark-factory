# FACTORY.md

This repository is the entry of Ebenworks for the Dark Factory Hackathon: a small factory of coding-agent seats, each with a standing mandate, that takes a job pasted into a BAND Desktop room and delivers a working service without a person steering the run.

## The seats

Four seats run in BAND Desktop on one machine. Each has its own mandate file with the four headings `Owns`, `Picks up work`, `Passes work on` and `Says no when`. The mandates hold no task detail: another team building something different could use them as written. `tools/check_mandate.py` checks that for endpoint paths, status codes, field names in code and superlatives, and the check passes on all four files.

| Seat | Mandate | What it does |
| --- | --- | --- |
| Planner | `mandates/planner.md` | Reads the job, writes down assumptions, orders the work into stages with tests, keeps the stage ledger |
| Builder | `mandates/builder.md` | Writes code and tests for one stage at a time and commits it |
| Checker | `mandates/checker.md` | Reruns each stage from a clean copy of the committed state and records the evidence |
| Releaser | `mandates/releaser.md` | Builds the finished work into a container and runs it with no outbound network |

All four seats use the OpenCode runtime. They share one working folder and are linked to their mandate files, so the file in this repository is the instruction the seat runs on.

## How a run goes

1. A person creates a room with the four seats and pastes the job once, addressed to the Planner.
2. The Planner writes a ledger file in the working folder (assumptions, stages, a test for each stage) and hands the first stage to the Builder with an @mention.
3. The Builder commits the stage and hands it to the Checker. The Checker reruns it and either passes it to the Planner or sends the failure back to the Builder.
4. When the ledger shows every stage as passed, the Planner asks the Releaser for the final run: image build, container start with no network, stage tests against the running service.
5. Nobody steers after step 1. Where the job leaves a gap, the Planner records an assumption and continues.

## Models, tools and credentials

- Runtime: OpenCode 1.19.6 as the coding agent of every seat, inside BAND Desktop 0.6.3.
- Models: the seats call OpenAI-compatible chat completions on a gateway of ours (Ebenworks' Njere Engine). The tier used by each seat is recorded in the run notes below. The gateway key is held by `tools/gateway_proxy.py`, a local pass-through, so the seats and the room transcript never contain it.
- No key or credential is in this repository.
- Credits: the calls ran on credits the company already holds. Nothing was bought for the entry.

## Reproduce it

1. Create four agents in BAND Desktop on the OpenCode runtime and link each to its file in `mandates/`.
2. Point OpenCode at any OpenAI-compatible endpoint. To keep the key out of the seats' reach, run `tools/gateway_proxy.py` with `GATEWAY_BASE_URL` and `GATEWAY_API_KEY` set and give OpenCode the local address.
3. Create a room with the four seats and paste a job addressed to the Planner.
4. Run the tests of this repository: `python3 -m unittest discover -s tests`.

## Run notes

To be completed after the run: job as posted, seats and tiers, stages passed, the clean-container proof, the room export in `room-export/` and the video.
