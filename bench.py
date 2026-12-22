"""Local speed benchmark: instant stage versus model stage.

Runs a scripted set of everyday clauses through the agent
with a fake brain that sleeps a fixed time per call, standing
in for a free-tier model round trip. The point is counting:
how many clauses never reach the model, and what that saves
at a stated per-call latency. The fake latency is an input,
not a measurement of any real provider.

  python bench.py            # 1500 ms fake model call
  python bench.py --model-ms 3000
"""

import argparse
import statistics
import time

from agent import Agent
from elements import ElementTable
from executor import FakeExecutor
from memory import ScreenMemory

CLAUSES = [
    "open chrome",
    "open youtube",
    "play lofi beats",
    "scroll down",
    "scroll down a lot",
    "more",
    "new tab",
    "next tab",
    "tab 3",
    "zoom in",
    "reload",
    "go back",
    "find invoice total",
    "press 7",
    "press enter",
    "copy",
    "paste",
    "select all",
    "save",
    "please open github",
    "search for python tutorials",
    "type hello world",
    "click sign in",
    "click the blue button in the corner",
    "what is the total on this page",
    "open youtub",
    "stop",
]


class FakeBrain:
    def __init__(self, model_ms):
        self.model_ms = model_ms
        self.calls = 0
        self.cache_hits = 0

    def decide(self, clause, frame=None, elements=None,
               memory_text=""):
        self.calls += 1
        time.sleep(self.model_ms / 1000.0)
        return {"type": "ask", "question": "fake brain",
                "risk": "medium"}


def run(model_ms=1500):
    memory = ScreenMemory()
    memory.remember("tab", "YouTube", "https://www.youtube.com")
    memory.remember("window", "Google Chrome", "Chrome_WidgetWin_1")
    elements = ElementTable([
        {"name": "Sign in", "role": "Button",
         "bounds": (100, 100, 80, 30)},
        {"name": "Search", "role": "Edit",
         "bounds": (0, 0, 200, 30)},
        {"name": "Settings", "role": "Button",
         "bounds": (300, 100, 80, 30)},
    ])
    brain = FakeBrain(model_ms)
    agent = Agent(FakeExecutor(), memory=memory, brain=brain,
                  elements_fn=lambda: elements,
                  log=lambda *a: None)
    rows = []
    for clause in CLAUSES:
        agent._last_clause = None  # bench repeats are real asks
        started = time.perf_counter()
        result = agent.handle_clause(clause)
        rows.append((clause, result.get("stage", "?"),
                     result["status"],
                     (time.perf_counter() - started) * 1000))
    instant = [r for r in rows if r[1] == "instant"]
    model = [r for r in rows if r[1] == "model"]
    print("clauses: %d, instant: %d, model: %d"
          % (len(rows), len(instant), len(model)))
    if instant:
        times = sorted(r[3] for r in instant)
        print("instant ms: median %.3f, max %.3f"
              % (statistics.median(times), times[-1]))
    print("model calls: %d of %d clauses"
          % (brain.calls, len(rows)))
    print("at %d ms per model call, instant stage saved "
          "about %.1f s on this set"
          % (model_ms, len(instant) * model_ms / 1000.0))
    for clause, stage, status, ms in rows:
        print("%-38s %-8s %-10s %8.3f ms"
              % (clause, stage, status, ms))
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="bench")
    parser.add_argument("--model-ms", type=int, default=1500)
    args = parser.parse_args()
    run(args.model_ms)
