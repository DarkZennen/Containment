"""Finding the mod that crashes a dedicated server.

Each round: stop the server through its game panel, send a test set of mods,
start it, and watch its log. A round passes when the server finishes starting
("Engine is initialized") and keeps running for a while; it fails when the log
shows a crash or the server goes off by itself. First the server is started with
none of the mods, to make sure the crash comes from them at all."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from . import server
from .core import Manager
from .logs import log
from .panel import Panel
from .steam import Problem, ci

READY = "Engine is initialized"
CRASH = ("=== Critical error: ===", "Fatal error!", "Unhandled Exception", "appError called")


@dataclass
class Run:
    """What the finder is doing, read by the window while it runs."""
    notes: list = field(default_factory=list)
    stop: bool = False
    round: int = 0
    rounds: int = 0
    culprit: str = ""
    outcome: str = ""  # found, none, baseline, stopped
    by_hand: bool = False   # the person joins the server each round and says whether it crashed
    waiting: bool = False   # waiting for their answer
    answer: str = ""        # "crashed" or "fine"

    def say(self, text: str):
        self.notes.append(time.strftime("%H:%M:%S ") + text)
        log.info("Server crash finder: %s", text)


def _crashed_since(root: Path, since: float) -> str:
    """A crash recorded since `since`: in the game's log, a log it moved aside when it started again,
    or a crash report folder. Returns what was found, or ""."""
    saved = ci(root, "Saved")
    logs = ci(saved, "Logs")
    try:
        files = [f for f in logs.iterdir() if f.suffix.lower() == ".log"] if logs.is_dir() else []
    except OSError:
        files = []
    for f in files:
        try:
            if f.stat().st_mtime < since - 2:
                continue
            text = f.read_text(errors="replace")
        except OSError:
            continue
        if any(c in text for c in CRASH):
            return f.name
    crashes = ci(saved, "Crashes")
    try:
        for d in crashes.iterdir() if crashes.is_dir() else []:
            if d.stat().st_mtime >= since - 2:
                return "a crash report"
    except OSError:
        pass
    return ""


def _log_file(root: Path) -> Path:
    return ci(root, "Saved", "Logs", "AbioticFactor.log")


def boot(m: Manager, s: dict, panel: Panel, ids: set, run: Run, settle: float = 180,
         timeout: float = 600, poll: float = 3) -> bool:
    """Send `ids` to the server, start it, and report whether it starts and stays up."""
    names = [x.name for x in m.mods if x.id in ids]
    run.say("Stopping the server…")
    panel.stop(lambda: run.stop)
    if run.stop:
        raise Problem("Stopped.")
    server.sync(m, s, only=set(ids))
    run.say(f"Starting it with {len(names)} mod{'s' if len(names) != 1 else ''}: "
            + (", ".join(names) if names else "none") + ".")
    root = Path(s["path"])
    started = time.time()
    panel.power("start")
    ready_at = 0.0
    seen_running = False
    best_up = 0
    end = started + timeout
    run.answer, run.waiting = "", False
    while time.time() < end:
        if run.stop:
            run.waiting = False
            raise Problem("Stopped.")
        time.sleep(poll)
        found = _crashed_since(root, started)
        if found:
            run.waiting = False
            run.say(f"It crashed (seen in {found}).")
            return False
        lf = _log_file(root)
        text = ""
        try:
            if lf.is_file() and lf.stat().st_mtime >= started - 2:
                text = lf.read_text(errors="replace")
        except OSError:
            text = ""
        if READY in text and not ready_at:
            ready_at = time.time()
            run.say("It finished starting. " + ("Join it now and play a bit, then say whether it crashed."
                                                if run.by_hand else "Making sure it stays up…"))
            run.waiting = run.by_hand
        state, up = panel.status()
        if up and best_up and up + 5000 < best_up:
            run.waiting = False
            run.say("The panel restarted it by itself, so it crashed.")
            return False
        best_up = max(best_up, up)
        seen_running |= state in ("starting", "running")
        if seen_running and state == "offline":
            run.waiting = False
            run.say("It shut down by itself, so it crashed.")
            return False
        if run.by_hand:
            if run.answer:
                run.waiting = False
                ok = run.answer == "fine"
                run.say("You said it works." if ok else "You said it crashed.")
                return ok
            if ready_at:
                end = max(end, time.time() + 60)  # wait for them as long as it takes
        elif ready_at and time.time() - ready_at >= settle:
            run.say("It runs fine.")
            return True
    raise Problem("The server neither finished starting nor crashed within 10 minutes. Check it in the game panel.")


def find(m: Manager, s: dict, panel: Panel, run: Run, **boot_args) -> Run:
    suspects = [it.mod_id for it in server.plan(m, s) if it.send and not it.blocked]
    name = {x.id: x.name for x in m.mods}
    if not suspects:
        raise Problem("No mods are set to go to this server.")
    run.rounds = 1 + max(1, (len(suspects) - 1).bit_length())
    run.say(f"Looking for the crashing mod among {len(suspects)} mods. This takes about {run.rounds} restarts.")
    run.round = 1
    if not boot(m, s, panel, set(), run, **boot_args):
        run.outcome = "baseline"
        run.say("The server crashes even with none of your mods, so the cause isn't one of them. Mods put on the "
                "server by hand, or the server's own files, are the next place to look.")
        return run
    innocent: list[str] = []
    while len(suspects) > 1:
        run.round += 1
        testing = suspects[: len(suspects) // 2]
        if boot(m, s, panel, set(innocent) | set(testing), run, **boot_args):
            innocent += testing
            suspects = [x for x in suspects if x not in testing]
        else:
            suspects = testing
        run.say(f"{len(suspects)} suspect{'s' if len(suspects) != 1 else ''} left.")
    # The last one standing still has to be shown to crash: it may need another mod to go wrong.
    run.round += 1
    culprit = suspects[0]
    if boot(m, s, panel, set(innocent) | {culprit}, run, **boot_args):
        run.outcome = "none"
        run.say("The server started with every mod, so the crash didn't happen again. It may depend on the world, "
                "or happen only now and then.")
        return run
    run.culprit, run.outcome = culprit, "found"
    run.say(f"Found it: {name.get(culprit, culprit)} crashes the server.")
    return run


def finish(m: Manager, s: dict, panel: Panel, run: Run, leave_out: bool, start: bool = True):
    """Put the server's normal mods back (without the culprit, if asked), and start it."""
    if leave_out and run.culprit:
        skip = s.setdefault("skip", [])
        if run.culprit not in skip:
            skip.append(run.culprit)
        force = s.setdefault("force", [])
        if run.culprit in force:
            force.remove(run.culprit)
    panel.stop()
    server.sync(m, s)
    m.save()
    if start:
        panel.power("start")
