# BidWright AI Dark Factory

For the judges of the Dark Factory Hackathon, and for any team that wants to set up the same factory.

Ebenworks is an international AI-native product company working to expand opportunity in Africa. This repository is its entry, from the team behind BidWright Tender AI (BidWright AI for short): four coding agents, each with a written job description, take one job pasted into a BAND Desktop room and carry it through planning, building, independent checking and a container run with no network. After the first message, nobody steers.

[FACTORY.md](FACTORY.md) explains the four agents, how a run goes, what they run on and how to reproduce the setup.

## What is in this repository

| Path | What it holds |
| --- | --- |
| `FACTORY.md` | The factory on one page. |
| `mandates/` | One standing mandate per agent. No task detail, so another team can use them as written. |
| `tools/check_mandate.py` | Checks that a mandate stays free of task detail. Python standard library only. |
| `tools/gateway_proxy.py` | A local forwarder that holds the model API key so the agents never see it. Python standard library only. |
| `tests/` | Tests for both tools. |
| `LICENSE` | MIT. |

## Run the checks

```
python3 tools/check_mandate.py mandates/*.md
python3 -m unittest discover -s tests
```

The first command prints `checked 4 files, 0 findings` and exits 0. Both commands need only Python 3.

No keys or credentials are in this repository.
