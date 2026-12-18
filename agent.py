"""Observer and agent loop.

The observer is the always-on part. It polls the frame ring,
and when the screen changes it refreshes screen memory: open
windows, and optionally browser tabs/bookmarks read from the
browser profile on disk. It never acts, never calls the model,
never speaks. It only remembers, so commands start informed.

The agent loop takes clauses as they stream in, routes each
through safety, then the local router, then the model only if
needed, and executes. A clause that needs confirmation pauses
that clause, not the whole command.
"""

import json
import os
import time

from capture import FrameRing
from memory import ScreenMemory
from router import route
from safety import check, redact
from stream import ClauseStream


def chrome_bookmarks(profile_dir=None):
    """Bookmarks from Chrome's profile file, read-only."""
    if profile_dir is None:
        local = os.environ.get("LOCALAPPDATA", "")
        profile_dir = os.path.join(
            local, "Google", "Chrome", "User Data", "Default")
    path = os.path.join(profile_dir, "Bookmarks")
    entries = []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return entries

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "url":
                entries.append({"kind": "bookmark",
                                "title": node.get("name", ""),
                                "detail": node.get("url", "")})
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data.get("roots", {}))
    return entries


class Observer:
    def __init__(self, source, memory=None, windows_fn=None,
                 bookmarks_fn=None):
        self.ring = FrameRing(source)
        self.memory = memory or ScreenMemory()
        self.windows_fn = windows_fn
        self.bookmarks_fn = bookmarks_fn

    def poll_once(self):
        """One observation tick. Returns True if screen changed."""
        changed = self.ring.poll()
        if changed:
            if self.windows_fn:
                try:
                    self.memory.remember_many(self.windows_fn())
                except Exception:
                    pass
            if self.bookmarks_fn:
                try:
                    self.memory.remember_many(self.bookmarks_fn())
                except Exception:
                    pass
        return changed

    def run(self, interval=1.0, ticks=None, sleep=time.sleep):
        done = 0
        while ticks is None or done < ticks:
            self.poll_once()
            done += 1
            if ticks is None or done < ticks:
                sleep(interval)
        return done


class Agent:
    def __init__(self, executor, memory=None, brain=None,
                 observer=None, confirm_fn=None, log=print):
        self.executor = executor
        self.memory = memory or ScreenMemory()
        self.brain = brain
        self.observer = observer
        self.confirm_fn = confirm_fn or (lambda clause, action: False)
        self.log = log
        self.stream = ClauseStream()
        self.results = []

    def handle_clause(self, clause):
        action = route(clause, memory=self.memory)
        verdict, risk, reason = check(clause, action)
        if verdict == "deny":
            result = {"clause": clause, "status": "denied",
                      "reason": reason}
            self.results.append(result)
            self.log("DENIED  %s (%s)" % (clause, reason))
            return result
        if action is None and verdict == "confirm":
            result = {"clause": clause, "status": "awaiting-confirm",
                      "reason": reason, "action": None}
            self.results.append(result)
            self.log("CONFIRM %s (%s)" % (clause, reason))
            return result
        if action is None:
            if self.brain is None:
                result = {"clause": clause, "status": "needs-model",
                          "reason": "no local route, no model key"}
                self.results.append(result)
                self.log("MODEL?  %s (no key configured)" % clause)
                return result
            frame = self.observer.ring.latest if self.observer else None
            action = self.brain.decide(
                clause, frame=frame,
                memory_text=self.memory.describe())
            verdict, risk, reason = check(clause, action)
            if verdict == "deny":
                result = {"clause": clause, "status": "denied",
                          "reason": reason}
                self.results.append(result)
                return result
        if action.get("type") in ("done", "ask"):
            result = {"clause": clause, "status": action["type"],
                      "reason": action.get("reason")
                                or action.get("question", "")}
            self.results.append(result)
            self.log("%s  %s" % (action["type"].upper(), clause))
            return result
        if verdict == "confirm" and not self.confirm_fn(clause, action):
            result = {"clause": clause, "status": "awaiting-confirm",
                      "reason": reason, "action": action}
            self.results.append(result)
            self.log("CONFIRM %s (%s)" % (clause, reason))
            return result
        outcome = self.executor.execute(action)
        result = {"clause": clause, "status": "done",
                  "action": action, "outcome": outcome}
        self.results.append(result)
        self.log("DONE    %s -> %s" % (clause, redact(str(outcome))))
        return result

    def feed_partial(self, partial_text):
        """Streaming entry point: execute clauses as they complete."""
        return [self.handle_clause(c)
                for c in self.stream.feed(partial_text)]

    def finish(self, final_text=None):
        return [self.handle_clause(c)
                for c in self.stream.finish(final_text)]

    def run_command(self, text):
        """Whole command at once, still clause by clause in order."""
        self.stream = ClauseStream()
        results = self.feed_partial(text)
        results.extend(self.finish(text))
        return results
