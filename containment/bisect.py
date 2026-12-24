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


def _mod(m: Manager, b: dict):
    mod = next((x for x in m.mods if x.id == b.get("mod")), None)
    if mod is None:
        raise Problem("The mod being narrowed down isn't installed any more.")
    return mod


def _apply(m: Manager, b: dict):
    on = set(b["innocent"]) | set(b["testing"])
    if b.get("mode") == "parts":  # one mod's parts; the parts that were already off stay off
        mod = _mod(m, b)
        m._apply_parts(mod, set(b["before"]) | (set(b["all"]) - on))
        return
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


def start_parts(m: Manager, mod) -> dict:
    """Narrow a crash down to one part of a mod (a set of pak files or a UE4SS folder)."""
    if not m.active or not mod.enabled:
        raise Problem(f"Turn {mod.name} on (and Mods active) before narrowing it down.")
    parts = [k for k, _n, on in m.parts(mod) if on]
    if len(parts) < 2:
        raise Problem(f"{mod.name} needs at least two parts switched on to narrow down.")
    b = {"mode": "parts", "mod": mod.id, "before": m.parts_off(mod), "all": parts, "start": [],
         "candidates": parts, "innocent": [], "testing": parts[: len(parts) // 2], "round": 1}
    m.extra["bisect"] = b
    _apply(m, b)
    m.save()
    log.info("Crash finder started on the %d parts of %s", len(parts), mod.name)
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
    if b.get("mode") == "parts":
        mod = _mod(m, b)
        m._apply_parts(mod, set(b["before"]) | ({culprit} if culprit else set()))
        m.save()
        log.info("Crash finder finished on %s%s", mod.name, f"; turned off part {culprit}" if culprit else "")
        return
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
