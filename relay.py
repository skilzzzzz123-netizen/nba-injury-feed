"""The feed's clock (drafted Dec 29 2026). GitHub starts this repo's SCHEDULED runs hours late (3-8 hours since Dec 19
2026), but a run started by hand or by another run starts within minutes. So the feed keeps its own time: relay.yml
waits on a GitHub environment's wait timer (no machine runs while it waits), then this script does one step:
    1. if a job of the plan below is due, start it (fetch.yml, or window.yml for the minutes left in its window);
    2. start the next relay run with the longest wait timer that fits before the next job.
The environments relay-10, relay-60 and relay-480 hold the wait timers (minutes); they are repo settings, not files.
relay.yml's own schedule is only the spare key: it restarts the chain if it ever breaks, and does nothing while another
relay run is waiting. Times are America/New_York, so the clocks changing needs no edit.
Undo: disable or delete relay.yml. fetch.yml and window.yml are unchanged and keep their own schedules."""
import json, os, subprocess, sys, time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
# (start, last moment it is still worth starting, workflow, end of the window or None)
PLAN = [("01:20", "02:30", "fetch.yml", None), ("11:35", "13:00", "fetch.yml", None), ("13:35", "15:30", "fetch.yml", None),
        ("15:50", "18:50", "window.yml", "19:00"), ("20:05", "22:40", "window.yml", "22:50"),
        ("23:20", "23:59", "fetch.yml", None)]
TIMERS = (480, 60, 10)          # minutes; an environment relay-<n> exists for each
MAX_MINUTES = 190               # window.yml's job is stopped at 200
LIVE = ("queued", "in_progress", "waiting", "pending", "requested")


def at(day, hhmm):
    return datetime(day.year, day.month, day.day, int(hhmm[:2]), int(hhmm[3:]), tzinfo=ET)


def due(now):
    """The plan's entry whose starting time has come and is not over: (workflow, minutes or None), else None."""
    for start, last, wf, end in PLAN:
        if at(now, start) <= now <= at(now, last):
            mins = None if end is None else min(MAX_MINUTES, int((at(now, end) - now).total_seconds() // 60))
            return wf, mins
    return None


def next_start(now):
    """The next starting time after now."""
    for d in (0, 1):
        day = now + timedelta(days=d)
        for start, *_ in PLAN:
            if at(day, start) > now:
                return at(day, start)


def timer(now, target):
    """The longest wait timer that ends by the target; 0 when it is under the shortest one away."""
    left = (target.astimezone(ZoneInfo("UTC")) - now.astimezone(ZoneInfo("UTC"))).total_seconds() / 60
    return next((t for t in TIMERS if t <= left), 0)


def gh(*a):
    return subprocess.run(["gh", *a], check=True, capture_output=True, text=True, timeout=60).stdout


def runs(workflow):
    out = gh("api", f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/{workflow}/runs?per_page=30")
    return json.loads(out).get("workflow_runs", [])


def start(workflow, **fields):
    args = ["workflow", "run", workflow, "--ref", os.environ.get("GITHUB_REF_NAME", "main"), "-R", os.environ["GITHUB_REPOSITORY"]]
    for k, v in fields.items():
        args += ["-f", f"{k}={v}"]
    for i in range(4):
        try:
            gh(*args)
            print("started", workflow, fields or "")
            return True
        except Exception as e:
            print("start failed:", workflow, getattr(e, "stderr", "") or repr(e))
            time.sleep(20 * (i + 1))
    return False


def waited_ok(wait, created, now):
    """False when this run was meant to sit out a wait timer and did not: the environment exists without its timer
    (GitHub makes a missing environment by itself, with no rules). Going on would start run after run without a pause."""
    if not wait:
        return True
    want = int(wait.rsplit("-", 1)[1])
    return (now - created).total_seconds() / 60 >= want - 1


def step(now, me, relay_runs, live_runs, start, sleep, clock, wait="", created=None):
    """One step of the chain. Everything it touches is passed in, so it can be tested without GitHub."""
    if not waited_ok(wait, created, now):
        print(f"STOPPED: the environment {wait} has no wait timer. Set it in the repo's settings, then run relay.yml by hand")
        return "broken"
    others = [r for r in relay_runs if r["id"] != me and r["status"] in LIVE]
    if any(r["status"] != "in_progress" or r["id"] < me for r in others):
        print("another relay run is alive: nothing to do")
        return "spare"
    target = next_start(now)
    if due(now) is None and timer(now, target) == 0:      # under 10 minutes to go: wait here
        sleep(max(0, (target - now).total_seconds()) + 1)
        now = clock()
    job = due(now)
    if job:
        wf, mins = job
        if any(r["status"] in LIVE for r in live_runs(wf)):
            print(wf, "is already alive")
        else:
            start(wf, **({} if mins is None else {"minutes": mins}))
        now = clock()
    t = timer(now, next_start(now)) or TIMERS[-1]
    if not start("relay.yml", wait=f"relay-{t}"):
        print("the chain is broken here: relay.yml's schedule restarts it")
        return "broken"
    return "ok"


if __name__ == "__main__":
    clock = lambda: datetime.now(ET)
    me, wait = int(os.environ["GITHUB_RUN_ID"]), os.environ.get("WAIT", "")
    mine = json.loads(gh("api", f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{me}"))
    created = datetime.fromisoformat(mine["created_at"].replace("Z", "+00:00"))
    r = step(clock(), me, runs("relay.yml"), runs, start, time.sleep, clock, wait, created)
    sys.exit(1 if r == "broken" else 0)
