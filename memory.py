"""Screen memory: what is on the screen, indexed before you ask.

This is the always-on part. The observer keeps this store fresh:
open windows, browser tabs, bookmarks, and the clickable
elements currently visible. When a command arrives, the agent
looks here first. "Open YouTube" resolves to the tab that is
already open, or the bookmark, without a model call and without
searching the screen from zero.

Entries expire. A tab closed ten minutes ago must not be
"remembered" as open, so every entry carries a timestamp and
search ignores anything older than its TTL.
"""

import time
from dataclasses import dataclass, field


@dataclass
class Entry:
    kind: str          # window, tab, bookmark, element, app
    title: str
    detail: str = ""   # url, app name, element role
    bounds: tuple = ()  # (x, y, w, h) when known
    seen_at: float = field(default_factory=time.time)

    def fresh(self, ttl, now=None):
        return (now or time.time()) - self.seen_at <= ttl


class ScreenMemory:
    def __init__(self, ttl=120.0):
        self.ttl = ttl
        self.entries = {}   # (kind, title.lower()) -> Entry

    def remember(self, kind, title, detail="", bounds=()):
        if not title:
            return
        self.entries[(kind, title.lower())] = Entry(
            kind, title, detail, bounds)

    def remember_many(self, items):
        for item in items:
            self.remember(**item)

    def forget_stale(self, now=None):
        now = now or time.time()
        self.entries = {k: v for k, v in self.entries.items()
                        if v.fresh(self.ttl, now)}

    def search(self, query, kinds=None):
        """Best matches first: exact, prefix, then substring."""
        self.forget_stale()
        q = query.lower().strip()
        scored = []
        for entry in self.entries.values():
            if kinds and entry.kind not in kinds:
                continue
            title = entry.title.lower()
            if title == q:
                score = 3
            elif title.startswith(q) or q in title.split():
                score = 2
            elif q in title or q in entry.detail.lower():
                score = 1
            else:
                continue
            scored.append((score, entry.seen_at, entry))
        scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
        return [entry for _, _, entry in scored]

    def summary(self):
        self.forget_stale()
        counts = {}
        for entry in self.entries.values():
            counts[entry.kind] = counts.get(entry.kind, 0) + 1
        return counts

    def describe(self, limit=12, query=None):
        """Compact text form for the model prompt.

        With a query, only entries matching its words are
        listed, best first. A short relevant memory beats a
        long complete one: fewer prompt tokens, faster reply,
        and the model is not distracted by unrelated tabs.
        """
        self.forget_stale()
        entries = list(self.entries.values())
        if query:
            hits = []
            for word in query.lower().split():
                if len(word) >= 3:
                    hits.extend(self.search(word))
            seen = set()
            ranked = []
            for entry in hits:
                key = (entry.kind, entry.title.lower())
                if key not in seen:
                    seen.add(key)
                    ranked.append(entry)
            entries = ranked or entries[:limit]
        lines = []
        for entry in entries[:limit]:
            line = "%s: %s" % (entry.kind, entry.title)
            if entry.detail:
                line += " (%s)" % entry.detail
            lines.append(line)
        return "\n".join(lines)
