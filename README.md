# BidWright AI Dark Factory

A four-seat coding-agent factory for the Dark Factory Hackathon, built by Ebenworks. A person pastes one job into a BAND Desktop room. The Planner, Builder, Checker and Releaser seats take it from there: stages, code, independent checks and a final proof that the service starts in a container with no outbound network.

Read [FACTORY.md](FACTORY.md) first. It explains the seats, how a run goes, the models and tools used, and how to reproduce the setup.

## What is here

| Path | What it holds |
| --- | --- |
| `mandates/` | One standing mandate per seat. Generic by design: no task detail. |
| `FACTORY.md` | The factory in one page: seats, run flow, models, tools, run notes. |
| `room-export/` | The BAND Desktop room transcript of the run (Room actions, Transcript, Download, Full transcript). |
| `service/` | The service the factory built, with its container recipe. |
| `tools/check_mandate.py` | Checks that a mandate stays generic. Standard library only. |
| `tools/gateway_proxy.py` | A local pass-through that holds the model API key so the seats never see it. Standard library only. |
| `tests/` | Tests for both tools. |

## Check the mandates and run the tests

```
python3 tools/check_mandate.py mandates/*.md
python3 -m unittest discover -s tests
```

The first command prints `checked 4 files, 0 findings` and exits 0. Both commands need only Python 3.

## Licence

MIT. See [LICENSE](LICENSE). No keys or credentials are in this repository.
