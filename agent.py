"""Observer and agent loop.

The observer is the always-on part. It polls the frame ring,
and when the screen changes it refreshes screen memory: open
windows, and optionally browser tabs/bookmarks read from the
browser profile on disk. It never acts, never calls the model,
never speaks. It only remembers, so commands start informed.
Bookmarks are re-read only when the profile file's mtime
changes; parsing it on every screen change was pure waste.

The agent loop takes clauses as they stream in, routes each
through safety, then the local router, then the model only if
needed, and executes. A clause that needs confirmation pauses
that clause, not the whole command.

Speed instrumentation follows Skyfall's stage timings: every
clause records how long routing, safety, the model and
execution took, and which stage answered. Without that, "make
it faster" is guesswork. Two more borrowed habits: a
speculative decide can start on a stable partial transcript
while the user is still speaking, and is only used if the
final clause and the screen fingerprint still match; and
after an action the agent can wait for the screen to settle
instead of sleeping a fixed guess.
"""

import json
import os
import threading
import time

from capture import FrameRing
from memory import ScreenMemory
from router import route
from safety import check, redact
from stream import ClauseStream

_bookmarks_cache = {"path": None, "mtime": None, "entries": []}


def chrome_bookmarks(profile_dir=None):
    """Bookmarks from Chrome's profile file, read-only, cached.

    The file is parsed again only when its modification time
    changes, so the observer can ask on every screen change
    for free.
    """
    if profile_dir is None:
        local = os.environ.get("LOCALAPPDATA", "")
        profile_dir = os.path.join(
            local, "Google", "Chrome", "User Data", "Default")
    path = os.path.join(profile_dir, "Bookmarks")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return []
    if (_bookmarks_cache["path"] == path
            and _bookmarks_cache["mtime"] == mtime):
        return _bookmarks_cache["entries"]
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
    _bookmarks_cache.update(path=path, mtime=mtime,
                            entries=entries)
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
                 observer=None, confirm_fn=None, log=print,
                 elements_fn=None, front_app_fn=None,
                 settle=False, speculative=False):
        self.executor = executor
        self.memory = memory or ScreenMemory()
        self.brain = brain
        self.observer = observer
        self.confirm_fn = confirm_fn or (lambda clause, action: False)
        self.log = log
        self.elements_fn = elements_fn
        self.front_app_fn = front_app_fn
        self.settle = settle
        self.speculative = speculative
        self.stream = ClauseStream()
        self.results = []
        self.last_scroll = None
        self._last_clause = None
        self._last_clause_at = 0.0
        self._speculation = None
        self.stats = {"clauses": 0, "instant": 0, "model": 0,
                      "cache": 0, "declined": 0, "denied": 0,
                      "speculative_hits": 0}

    def _front_app(self):
        if self.front_app_fn:
            try:
                return self.front_app_fn()
            except Exception:
                return None
        windows = [e for e in self.memory.entries.values()
                   if e.kind == "window"]
        if windows:
            return max(windows, key=lambda e: e.seen_at).title
        return None

    def _elements(self):
        if self.elements_fn:
            try:
                return self.elements_fn()
            except Exception:
                return None
        return None

    def handle_clause(self, clause):
        started = time.perf_counter()
        timings = {}
        self.stats["clauses"] += 1

        # Duplicate gate: speech endpointing can deliver the
        # same final twice. An identical clause inside 800 ms
        # is a repeat delivery, not a second request.
        now = time.monotonic()
        if (clause.strip().lower() == self._last_clause
                and now - self._last_clause_at < 0.8):
            result = {"clause": clause, "status": "duplicate",
                      "reason": "same clause inside 800 ms"}
            self.results.append(result)
            return result
        self._last_clause = clause.strip().lower()
        self._last_clause_at = now

        elements = self._elements()
        t0 = time.perf_counter()
        action = route(clause, memory=self.memory,
                       front_app=self._front_app(),
                       last_scroll=self.last_scroll,
                       elements=elements)
        timings["route_ms"] = (time.perf_counter() - t0) * 1000
        stage = "instant" if action is not None else "model"
        verdict, risk, reason = check(clause, action)
        if verdict == "deny":
            self.stats["denied"] += 1
            result = {"clause": clause, "status": "denied",
                      "reason": reason, "stage": stage,
                      "timings": timings}
            self.results.append(result)
            self.log("DENIED  %s (%s)" % (clause, reason))
            return result
        if action is None and verdict == "confirm":
            result = {"clause": clause, "status": "awaiting-confirm",
                      "reason": reason, "action": None,
                      "stage": stage, "timings": timings}
            self.results.append(result)
            self.log("CONFIRM %s (%s)" % (clause, reason))
            return result
        if action is None:
            if self.brain is None:
                result = {"clause": clause, "status": "needs-model",
                          "reason": "no local route, no model key",
                          "stage": stage, "timings": timings}
                self.results.append(result)
                self.log("MODEL?  %s (no key configured)" % clause)
                return result
            frame = self.observer.ring.latest if self.observer else None
            t0 = time.perf_counter()
            action = self._decide(clause, frame, elements)
            timings["model_ms"] = (time.perf_counter() - t0) * 1000
            verdict, risk, reason = check(clause, action)
            if verdict == "deny":
                self.stats["denied"] += 1
                result = {"clause": clause, "status": "denied",
                          "reason": reason, "stage": stage,
                          "timings": timings}
                self.results.append(result)
                return result
        if action.get("type") in ("done", "ask", "decline", "stop"):
            status = action["type"]
            if status == "decline":
                self.stats["declined"] += 1
            result = {"clause": clause, "status": status,
                      "reason": action.get("reason")
                                or action.get("question", ""),
                      "stage": stage, "timings": timings}
            self.results.append(result)
            self.log("%s  %s" % (status.upper(), clause))
            return result
        if verdict == "confirm" and not self.confirm_fn(clause, action):
            result = {"clause": clause, "status": "awaiting-confirm",
                      "reason": reason, "action": action,
                      "stage": stage, "timings": timings}
            self.results.append(result)
            self.log("CONFIRM %s (%s)" % (clause, reason))
            return result
        t0 = time.perf_counter()
        outcome = self.executor.execute(action)
        timings["exec_ms"] = (time.perf_counter() - t0) * 1000
        if action.get("type") == "scroll":
            self.last_scroll = action["amount"]
        if self.settle and self.observer:
            t0 = time.perf_counter()
            self.observer.ring.wait_settled()
            timings["settle_ms"] = (time.perf_counter() - t0) * 1000
        self.stats[stage] += 1
        timings["total_ms"] = (time.perf_counter() - started) * 1000
        result = {"clause": clause, "status": "done",
                  "action": action, "outcome": outcome,
                  "stage": stage, "timings": timings}
        self.results.append(result)
        self.log("DONE    %s -> %s" % (clause, redact(str(outcome))))
        return result

    def _decide(self, clause, frame, elements):
        """Model decide, consuming a matching speculation."""
        spec = self._speculation
        self._speculation = None
        if spec and spec["clause"] == clause.strip().lower():
            fingerprint = frame.fingerprint() if frame else None
            if spec["fingerprint"] == fingerprint:
                spec["thread"].join(timeout=30)
                if spec.get("action") is not None:
                    self.stats["speculative_hits"] += 1
                    return spec["action"]
        hits_before = getattr(self.brain, "cache_hits", 0)
        action = self.brain.decide(
            clause, frame=frame, elements=elements,
            memory_text=self.memory.describe(query=clause))
        if getattr(self.brain, "cache_hits", 0) > hits_before:
            self.stats["cache"] += 1
        return action

    def speculate(self, partial_clause):
        """Start deciding a stable partial clause in background.

        Only for clauses the router cannot answer, only with a
        brain, and the result is used solely if the final
        clause text and the screen fingerprint are unchanged.
        A wrong speculation costs one discarded model call, so
        this is opt-in.
        """
        if not self.speculative or self.brain is None:
            return False
        clause = partial_clause.strip().lower()
        if not clause or route(clause, memory=self.memory):
            return False
        if self._speculation and \
                self._speculation["clause"] == clause:
            return True
        frame = self.observer.ring.latest if self.observer else None
        elements = self._elements()
        spec = {"clause": clause,
                "fingerprint": frame.fingerprint() if frame else None,
                "action": None}
        def _run():
            try:
                spec["action"] = self.brain.decide(
                    partial_clause, frame=frame, elements=elements,
                    memory_text=self.memory.describe(
                        query=partial_clause))
            except Exception:
                spec["action"] = None
        spec["thread"] = threading.Thread(target=_run, daemon=True)
        self._speculation = spec
        spec["thread"].start()
        return True

    def feed_partial(self, partial_text):
        """Streaming entry point: execute clauses as they complete."""
        results = [self.handle_clause(c)
                   for c in self.stream.feed(partial_text)]
        # The unsettled tail may be the next clause. Speculate
        # on it while the user finishes speaking.
        if self.speculative:
            from stream import split_clauses
            _, tail = split_clauses(partial_text, final=False)
            if tail:
                self.speculate(tail)
        return results

    def finish(self, final_text=None):
        return [self.handle_clause(c)
                for c in self.stream.finish(final_text)]

    def run_command(self, text):
        """Whole command at once, still clause by clause in order."""
        self.stream = ClauseStream()
        results = self.feed_partial(text)
        results.extend(self.finish(text))
        return results
