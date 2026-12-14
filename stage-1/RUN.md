# Exposure service, stage 1

Build and run (no manual setup; the image needs no network at run time):

    docker build -t exposure-stage1 .
    docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage1

Check:

    curl -i http://localhost:8080/health

State is kept in `/app/data/state.json` inside the container. It is written
before each successful response, so it survives a restart of the container.

## State layout

File: `/app/data/state.json` (JSON, one object, rewritten atomically with fsync
on every successful change). Top-level keys:

- `day`: highest accepted `day`, starts at 0.
- `teams`: list of `{"team_id"}`.
- `deployments`: list of `{"deployment_id", "team_id", "criticality", "windows"
  (sorted), "packages" (list of {"package", "version"}, empty until a scan),
  "last_scan_day" (null until a scan)}`.
- `callers`: list of token holders, each `{"kind": "team"|"feed"|"scanner"|"ops",
  "token"}`, plus `"team_id"` for kind `team`. `authenticate()` in server.py
  resolves a Bearer token against this list; later items use its `kind`.
- `releases`, `advisories`, `scans`, `plans`: empty lists, filled by later items.

`POST /_test/reset` replaces the whole object. Auth is not yet applied to any
route; only `/health` and `/_test/reset` are routed in this item.
