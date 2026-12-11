# The factory

This page is for the Dark Factory Hackathon judges and for a team that wants to run the same setup. It describes a job pasted once into a BAND Desktop room, handed from agent to agent until a working service exists and has been proven to start in a container with no outbound network.

A **seat** is one coding agent with one job. A **mandate** is the short file that gives a seat its job and its limits. Four seats run in BAND Desktop on one machine and share one working folder.

## The four seats

| Seat and file | What the seat does |
| --- | --- |
| Planner, `mandates/planner.md` | Reads the job, writes down its assumptions, orders the work into stages with a test for each, and keeps the stage ledger. |
| Builder, `mandates/builder.md` | Writes the code and tests for one stage at a time and commits it. |
| Checker, `mandates/checker.md` | Reruns each stage from a clean copy of the committed state and records the evidence. |
| Releaser, `mandates/releaser.md` | Builds the finished work into a container and runs it with no outbound network. |

Each mandate has four headings: `Owns`, `Picks up work`, `Passes work on` and `Says no when`. The mandates hold no task detail. `tools/check_mandate.py` looks for endpoint paths, status codes, field names in code and superlatives, and finds none in the four files.

## How a run goes

1. A person creates a room with the four seats and pastes the job once, addressed to the Planner.
2. The Planner writes a ledger file in the working folder (assumptions, stages, a test for each stage) and hands the first stage to the Builder with an @mention.
3. The Builder commits the stage and hands it to the Checker. The Checker reruns it and either passes it to the Planner or sends the failure back to the Builder.
4. When the ledger shows every stage as passed, the Planner asks the Releaser for the final run: image build, container start with no network, stage tests against the running service.
5. Nobody steers after step 1. Where the job leaves a gap, the Planner records an assumption and continues.

## What the seats run on

Every seat uses the OpenCode runtime (version 1.19.6) inside BAND Desktop 0.6.3. A seat's model is a setting in its OpenCode configuration, so the factory does not depend on one model. OpenCode talks to any endpoint that speaks the OpenAI chat-completions format, the request format most model providers accept.

The model API key stays out of the seats' reach. `tools/gateway_proxy.py` is a small forwarder on the same machine: OpenCode sends its requests to the local address, and the forwarder adds the real key from its own environment and passes the request on. The key is never written to a file or a log, and the room transcript never contains it.

## Reproduce it

1. Create four agents in BAND Desktop on the OpenCode runtime and link each to its file in `mandates/`.
2. Run `tools/gateway_proxy.py` with `GATEWAY_BASE_URL` and `GATEWAY_API_KEY` set, and give OpenCode the local address as its endpoint. Or point OpenCode straight at your own endpoint.
3. Create a room with the four seats and paste a job addressed to the Planner.
4. Run the tests of this repository: `python3 -m unittest discover -s tests`.
