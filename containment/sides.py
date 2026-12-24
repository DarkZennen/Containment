"""Where a mod needs to be installed: players' PCs, the server, or both.

Nexus has no tag for this in Abiotic Factor, so it's read from what authors
write on their mod pages ("Don't install the mod on a dedicated server",
"only the host needs it", "install on both"). When a page says nothing, the
mod is treated as needed on both, the safe choice for multiplayer.
"""
from __future__ import annotations

import re

LABELS = {
    "client": "Players' PCs only",
    "server": "Server only",
    "both": "Server and players",
}
HOW = {"you": "set by you", "nexus": "from its Nexus page", "guess": "its Nexus page doesn't say"}

_S = r"(?:a |the |your |any )?(?:dedicated |multiplayer )?(?:server|host)"
_P = r"(?:clients?|players?|other players|friends|everyone else)"
_PATTERNS = {
    "client": [
        r"client[\s-]*side\s+only", r"\bclient[\s-]*only\b", r"only\s+(?:works\s+)?client[\s-]*side",
        rf"(?:do not|don't|dont|never|no need to)\s+(?:install|put|add|use)\s+(?:it|this|this mod|the mod|them)?\s*on\s+{_S}",
        rf"(?:not|isn't|is not)\s+(?:needed|required)\s+on\s+{_S}",
        rf"won'?t\s+(?:work|do anything)\s+on\s+{_S}",
        r"(?:only|just)\s+(?:needs?\s+to\s+be\s+)?(?:installed\s+)?on\s+(?:the |your |each )?(?:client|own pc|player'?s?\s+pc)",
    ],
    "server": [
        r"server[\s-]*side\s+only", r"\bserver[\s-]*only\b", r"host[\s-]*only\b", r"only\s+works\s+for\s+the\s+host",
        r"only\s+(?:the\s+)?(?:host|server)\s+(?:needs|has to|must)",
        rf"{_P}\s+(?:don't|do not|dont|won't|will not)\s+need",
        rf"no\s+need\s+for\s+{_P}", rf"(?:not|isn't|is not)\s+(?:needed|required)\s+(?:for|by|on)\s+{_P}",
        rf"(?:only|just)\s+(?:needs?\s+to\s+be\s+)?(?:installed\s+)?on\s+{_S}",
    ],
    "both": [
        r"(?:install(?:ed)?|needed|required|needs?\s+to\s+be|must\s+be)\s+(?:it\s+)?on\s+both",
        rf"both\s+(?:the\s+)?(?:server|host)\s+and\s+(?:the\s+|all\s+|every\s+|each\s+)?{_P}",
        rf"{_P}\s+and\s+(?:the\s+)?(?:server|host)\s+(?:both\s+)?(?:need|must|have to)",
        r"(?:every|all|each)\s+players?\s+(?:needs?|must|has to|have to|should)\s+(?:to\s+)?(?:have|install|use)",
        r"everyone\s+(?:needs?|must|has to)\s+(?:to\s+)?(?:have|install)",
        r"(?:server|host)\s+and\s+(?:all\s+)?clients?\b",
    ],
}
_COMPILED = {k: [re.compile(p, re.I) for p in v] for k, v in _PATTERNS.items()}


def detect(text: str) -> tuple[str, str]:
    """(side, the sentence that says so) from a mod page's text, or ("", "")."""
    text = re.sub(r"\s+", " ", text or "")
    hits = {}
    for side, pats in _COMPILED.items():
        for p in pats:
            if (m := p.search(text)) and (side not in hits or m.start() < hits[side][0]):
                hits[side] = (m.start(), m.end())
    if not hits:
        return "", ""
    side = "both" if "both" in hits or {"client", "server"} <= hits.keys() else next(iter(hits))
    a, b = hits.get(side, min(hits.values()))
    return side, _sentence(text, a, b)


def _sentence(text: str, a: int, b: int) -> str:
    start = max(text.rfind(c, 0, a) for c in ".!?\n") + 1
    ends = [i for i in (text.find(c, b) for c in ".!?\n") if i != -1]
    end = min(ends) + 1 if ends else len(text)
    s = text[start:end].strip()
    if len(s) > 160:  # keep it to the part that matters
        lo = max(0, a - start - 60)
        s = ("…" if lo else "") + s[lo:lo + 150].strip() + "…"
    return s


def effective(mod) -> tuple[str, str]:
    """(side, how it was decided) for a mod."""
    if getattr(mod, "side", ""):
        return mod.side, "you"
    if getattr(mod, "side_auto", ""):
        return mod.side_auto, "nexus"
    return "both", "guess"
