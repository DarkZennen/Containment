"""Finding the mod that crashes the game by halving the suspects.

Mods cleared in a round stay on, so a crash that needs two mods together is
still caught when the second one is tested."""
from __future__ import annotations

import math

from .core import Manager
from .logs import log
from .steam import Problem


def state(m: Manager) -> dict | None:
    return m.extra.get("bisect")


def rounds_left(b: dict) -> int:
    return max(1, math.ceil(math.log2(max(2, len(b["candidates"])))))


def _apply(m: Manager, b: dict):
    on = set(b["innocent"]) | set(b["testing"])
    errs = []
    for mod in m.mods:
        if mod.id not in b["start"]:
            continue
        want = mod.id in on
        if mod.enabled != want:
            try:
                m.set_enabled(mod, want, remember=False)
            except Problem as e:
                errs.append(f"{mod.name}: {e}")
    if errs:
        raise Problem("Some mods couldn't be switched: " + "; ".join(errs))


def start(m: Manager, only: list[str] | None = None) -> dict:
    if not m.active:
        raise Problem("Turn mods back on (Mods active) before looking for the crashing mod.")
    ids = [x.id for x in m.mods if x.enabled and (only is None or x.id in only)]
    if len(ids) < 2:
        raise Problem("There need to be at least two mods on to narrow down.")
    start_on = [x.id for x in m.mods if x.enabled]
    b = {"start": start_on, "candidates": ids, "innocent": [x for x in start_on if x not in ids],
         "testing": ids[: len(ids) // 2], "round": 1}
    m.extra["bisect"] = b
    _apply(m, b)
    m.save()
    log.info("Crash finder started with %d suspects", len(ids))
    return b


def answer(m: Manager, crashed: bool) -> dict:
    b = state(m)
    if not b:
        raise Problem("The crash finder isn't running.")
    if crashed:
        b["candidates"] = list(b["testing"])
    else:
        b["innocent"] += b["testing"]
        b["candidates"] = [x for x in b["candidates"] if x not in b["testing"]]
    log.info("Crash finder round %d: %s; %d suspect(s) left", b["round"], "crashed" if crashed else "fine",
             len(b["candidates"]))
    if len(b["candidates"]) <= 1:
        b["done"] = b["candidates"][0] if b["candidates"] else ""
        b["testing"] = []
    else:
        b["testing"] = b["candidates"][: len(b["candidates"]) // 2]
        b["round"] += 1
        _apply(m, b)
    m.save()
    return b


def finish(m: Manager, turn_off_culprit: bool):
    """Put every mod back as it was, optionally leaving the culprit off."""
    b = state(m)
    if not b:
        return
    culprit = b.get("done") if turn_off_culprit else ""
    m.extra.pop("bisect", None)
    errs = []
    for mod in m.mods:
        want = mod.id in b["start"] and mod.id != culprit
        if mod.enabled != want:
            try:
                m.set_enabled(mod, want, remember=mod.id == culprit)
            except Problem as e:
                errs.append(f"{mod.name}: {e}")
    m.save()
    log.info("Crash finder finished%s", f"; turned off {culprit}" if culprit else "")
    if errs:
        raise Problem("Some mods couldn't be switched back: " + "; ".join(errs))
