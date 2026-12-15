#!/usr/bin/env python3
"""EBE-20418: one line each time a stage run changes.  watch-stage.py N [--stop USD] [--stall MIN]
Exits (so the caller is told) when: today's gateway total (Seoul day) reaches --stop, nothing new for --stall minutes, or the planner posts its final report."""
import datetime, glob, json, os, re, subprocess, sys, time
F = os.environ["FACTORY_HOME"] + "/factory"
os.environ["PATH"] = os.environ["FACTORY_HOME"] + "/band/bin:" + os.environ["PATH"]
N = sys.argv[1]
stop = float(sys.argv[sys.argv.index("--stop") + 1]) if "--stop" in sys.argv else 4.7
stall = float(sys.argv[sys.argv.index("--stall") + 1]) if "--stall" in sys.argv else 10
room = open(f"{F}/s{N}.room").read().strip()
RES = f"{F}/kickoff/band-work/result"
HUMANS = set(os.environ.get("BAND_HUMAN_NAMES", "").split(","))
KST = datetime.timezone(datetime.timedelta(hours=9))

def messages():
    out, cur = [], None
    while True:
        cmd = ["band", "room", "messages", room, "--json"] + (["--cursor", cur] if cur else [])
        try:
            p = json.loads(subprocess.run(cmd, capture_output=True, text=True).stdout)
        except ValueError:   # the daemon is restarting (16 Dec: the stage 3 watcher died when the Desktop was restarted): wait and ask again
            time.sleep(20); out, cur = [], None; continue
        out += p["messages"]; cur = p.get("next_cursor")
        if not p.get("has_more") or not cur: break
    return out

def today_total():
    day = datetime.datetime.now(KST).date()
    start = datetime.datetime.combine(day, datetime.time(0), KST).astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    total, calls = 0.0, 0
    for line in open(f"{F}/gateway-usage.jsonl"):
        c = json.loads(line)
        if c["t"] >= start:
            total += c.get("cost_usd") or 0; calls += 1
    return total, calls

prev, last_change = "", time.time()
while True:
    msgs = messages()
    tx = [m for m in msgs if m["message_type"] == "text" and m["sender_name"] not in HUMANS]
    last = max((m["inserted_at"] for m in msgs), default="-")
    total, calls = today_total()
    commits = subprocess.run(["git", "-C", RES, "rev-list", "--count", "HEAD"], capture_output=True, text=True).stdout.strip()
    claimed = ""
    reports = sorted(glob.glob(f"{F}/kickoff/band-work/checks/s{N}-*/report.json"))
    if reports:
        try:
            r = json.load(open(reports[-1])); claimed = "%s:%s" % (os.path.basename(os.path.dirname(reports[-1])), r.get("claimed_stage"))
        except Exception: claimed = "unreadable"
    seats = {}
    for m in tx: seats[m["sender_name"]] = seats.get(m["sender_name"], 0) + 1
    line = "msgs=%d texts=%s last=%s commits=%s day_total=%.3f calls_today=%d latest_check=%s" % (len(msgs), seats, last[11:19], commits, total, calls, claimed or "-")
    if line != prev:
        print(datetime.datetime.now(KST).strftime("%H:%M:%S"), "s" + N, line, flush=True); prev = line; last_change = time.time()
    if total >= stop: print("COST STOP day_total=%.3f" % total, flush=True); break
    if time.time() - last_change > stall * 60: print("STALL: no change for %d minutes" % stall, flush=True); break
    final = [m for m in tx if m["sender_name"] == "Planner" and re.search(r"final report", str(m["content"]), re.I)]
    if final and claimed.endswith(":" + N): print("DONE: the planner posted a final report and the latest check claims stage", N, flush=True); break
    time.sleep(40)
