"""Premium local web UI for opendive. Stdlib only, no build step.

  python opendive.py ui            # preview mode, safe anywhere
  python opendive.py ui --live     # real Windows executor

The page is one self-contained document served by http.server
on 127.0.0.1. It is wired to the real code, not a mockup:
typing runs the real clause splitter, router and safety gate;
Run executes through the real Agent; the bench panel runs the
real bench. Default mode is preview: a FakeExecutor records
what would happen, so the UI is safe on any machine. Live
mode is opt-in from the command line, Windows only, badged in
the page, and confirmations still pause for a human in the UI.
Nothing here bypasses the safety gate.
"""

import json
import secrets
import statistics
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agent import Agent
from config import Config
from elements import ElementTable
from executor import FakeExecutor
from memory import ScreenMemory
from router import route
from safety import check, redact
from stream import split_clauses

MODULES = [("mss", "Screen capture"), ("PIL", "Screenshot encoding"),
           ("pyautogui", "Mouse and keyboard"),
           ("uiautomation", "Element table")]


def demo_memory():
    memory = ScreenMemory()
    memory.remember_many([
        {"kind": "window", "title": "Google Chrome",
         "detail": "Chrome_WidgetWin_1"},
        {"kind": "tab", "title": "YouTube",
         "detail": "https://www.youtube.com"},
        {"kind": "bookmark", "title": "GitHub",
         "detail": "https://github.com"},
    ])
    return memory


def demo_elements():
    return ElementTable([
        {"name": "Sign in", "role": "Button",
         "bounds": (100, 100, 80, 30)},
        {"name": "Search", "role": "Edit",
         "bounds": (0, 0, 200, 30)},
        {"name": "Settings", "role": "Button",
         "bounds": (300, 100, 80, 30)},
        {"name": "New Message", "role": "Button",
         "bounds": (420, 100, 120, 30)},
    ])


def stage_of(action):
    """Which cascade stage answered, for display."""
    if action is None:
        return "model"
    kind = action.get("type")
    if kind == "decline":
        return "declined"
    if kind == "focus":
        return "memory"
    if kind == "click" and "element" in action:
        return "label"
    return "instant"


def describe_action(action):
    if not action:
        return "needs the model"
    kind = action.get("type", "?")
    reason = action.get("reason", "")
    if kind == "hotkey":
        text = "press " + "+".join(action.get("keys", []))
    elif kind == "press":
        text = "press " + str(action.get("key", ""))
    elif kind == "scroll":
        text = "scroll %d" % action.get("amount", 0)
    elif kind == "focus":
        text = "focus " + str(action.get("title", ""))
    elif kind == "open_url":
        text = "open " + str(action.get("url", ""))
    elif kind == "open_app":
        text = "open app " + str(action.get("app", ""))
    elif kind == "click":
        text = "click %s,%s" % (action.get("x"), action.get("y"))
    elif kind == "type":
        text = "type %d chars" % len(action.get("text", ""))
    elif kind == "sequence":
        text = "sequence of %d steps" % len(action.get("actions", []))
    else:
        text = kind
    return text + (" · " + reason if reason else "")


class UiState:
    """One agent behind the page, plus pending confirmations."""

    def __init__(self, live=False):
        self.live = live
        self.pending = {}
        self.timings = []
        self.lock = threading.Lock()
        if live:
            if sys.platform != "win32":
                raise RuntimeError(
                    "live mode needs Windows; preview mode "
                    "works anywhere")
            from opendive import build_real_agent
            self.agent = build_real_agent(confirm=False)
            # Confirmations happen in the page, never silently.
            self.agent.confirm_fn = lambda clause, action: False
        else:
            self.agent = Agent(
                FakeExecutor(), memory=demo_memory(),
                confirm_fn=lambda clause, action: False,
                elements_fn=demo_elements,
                log=lambda *args: None)

    def status(self):
        config = Config.from_env()
        modules = []
        for name, why in MODULES:
            try:
                __import__(name)
                installed = True
            except ImportError:
                installed = False
            modules.append({"name": name, "why": why,
                            "installed": installed})
        stats = dict(self.agent.stats)
        stats["median_ms"] = (round(statistics.median(self.timings), 3)
                              if self.timings else None)
        stats["model_calls_saved"] = stats.get("instant", 0)
        return {
            "mode": "live" if self.live else "preview",
            "platform": sys.platform,
            "provider": config.provider,
            "model": config.model,
            "key_set": config.ready(),
            "modules": modules,
            "memory": self.agent.memory.summary(),
            "stats": stats,
        }

    def route_preview(self, text):
        """Real splitter + router + safety, nothing executed."""
        clauses, tail = split_clauses(text, final=False)
        items = [(clause, False) for clause in clauses]
        if tail:
            items.append((tail, True))
        rows = []
        for clause, pending in items:
            started = time.perf_counter()
            action = route(clause, memory=self.agent.memory,
                           front_app=self.agent._front_app(),
                           last_scroll=self.agent.last_scroll,
                           elements=self.agent._elements())
            ms = (time.perf_counter() - started) * 1000
            verdict, risk, reason = check(clause, action)
            rows.append({
                "clause": clause, "pending": pending,
                "stage": stage_of(action),
                "action": describe_action(action),
                "verdict": verdict, "risk": risk,
                "reason": reason, "ms": round(ms, 3),
            })
        return {"clauses": rows}

    def do(self, text):
        with self.lock:
            # A fresh command, not a speech repeat: clear the
            # duplicate gate so pressing Run twice works.
            self.agent._last_clause = None
            results = self.agent.run_command(text)
            rows = []
            for result in results:
                row = {key: result.get(key) for key in
                       ("clause", "status", "stage", "reason")}
                row["timings"] = {
                    key: round(value, 3) for key, value
                    in (result.get("timings") or {}).items()}
                if row["timings"].get("total_ms") is not None:
                    self.timings.append(row["timings"]["total_ms"])
                if result.get("action"):
                    row["action"] = describe_action(result["action"])
                if result.get("outcome"):
                    row["outcome"] = redact(str(result["outcome"]))
                if (result.get("status") == "awaiting-confirm"
                        and result.get("action")):
                    token = secrets.token_hex(8)
                    self.pending[token] = (result["clause"],
                                           result["action"])
                    row["confirm_token"] = token
                rows.append(row)
            return {"results": rows, "stats": self.status()["stats"]}

    def confirm(self, token, approved):
        with self.lock:
            item = self.pending.pop(token, None)
            if item is None:
                return {"status": "expired",
                        "reason": "no such pending confirmation"}
            clause, action = item
            if not approved:
                return {"status": "cancelled", "clause": clause}
            verdict, risk, reason = check(clause, action)
            if verdict == "deny":
                return {"status": "denied", "clause": clause,
                        "reason": reason}
            outcome = self.agent.executor.execute(action)
            return {"status": "done", "clause": clause,
                    "action": describe_action(action),
                    "outcome": redact(str(outcome))}

    def bench(self, model_ms=1500):
        import contextlib
        import io

        import bench as bench_module
        with self.lock, contextlib.redirect_stdout(io.StringIO()):
            rows = bench_module.run(model_ms)
        instant = [r for r in rows if r[1] == "instant"]
        model = [r for r in rows if r[1] == "model"]
        times = sorted(r[3] for r in instant)
        return {
            "clauses": len(rows), "instant": len(instant),
            "model": len(model), "model_ms": model_ms,
            "median_ms": round(statistics.median(times), 3)
            if times else None,
            "max_ms": round(times[-1], 3) if times else None,
            "saved_s": round(len(instant) * model_ms / 1000.0, 1),
            "rows": [{"clause": r[0], "stage": r[1],
                      "status": r[2], "ms": round(r[3], 3)}
                     for r in rows],
        }


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code, body, content_type):
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code, payload):
            self._send(code, json.dumps(payload),
                       "application/json")

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._send(200, PAGE, "text/html; charset=utf-8")
            elif self.path == "/api/status":
                self._json(200, state.status())
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length", 0))
                payload = json.loads(
                    self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                return self._json(400, {"error": "bad json"})
            if self.path == "/api/route":
                self._json(200, state.route_preview(
                    str(payload.get("text", ""))[:500]))
            elif self.path == "/api/do":
                text = str(payload.get("text", "")).strip()[:500]
                if not text:
                    return self._json(400, {"error": "empty command"})
                self._json(200, state.do(text))
            elif self.path == "/api/confirm":
                self._json(200, state.confirm(
                    str(payload.get("token", "")),
                    bool(payload.get("approved"))))
            elif self.path == "/api/bench":
                model_ms = payload.get("model_ms", 1500)
                model_ms = max(0, min(int(model_ms), 10000)) \
                    if isinstance(model_ms, (int, float)) else 1500
                self._json(200, state.bench(model_ms))
            else:
                self._json(404, {"error": "not found"})

    return Handler


def make_server(port=8765, live=False):
    state = UiState(live=live)
    server = ThreadingHTTPServer(("127.0.0.1", port),
                                 make_handler(state))
    server.ui_state = state
    return server


def serve(port=8765, live=False, open_browser=True):
    server = make_server(port=port, live=live)
    url = "http://127.0.0.1:%d" % server.server_address[1]
    mode = "LIVE, real input" if live else "preview, nothing real runs"
    print("opendive ui: %s  (%s)" % (url, mode))
    print("Ctrl+C to stop.")
    if open_browser:
        import webbrowser
        threading.Timer(0.4, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
    return 0


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>opendive</title>
<style>
:root{
  --bg:#f5f5f7; --text:#1d1d1f; --muted:#6e6e73; --faint:#86868b;
  --card:rgba(255,255,255,.72); --card-solid:#ffffff;
  --hairline:rgba(0,0,0,.08); --accent:#0071e3; --accent-text:#fff;
  --green:#248a3d; --amber:#b25000; --red:#d70015; --violet:#6e4bd8;
  --shadow:0 20px 60px rgba(0,0,0,.10),0 2px 10px rgba(0,0,0,.06);
  --shadow-sm:0 6px 24px rgba(0,0,0,.08),0 1px 4px rgba(0,0,0,.05);
  --aurora1:rgba(0,113,227,.20); --aurora2:rgba(110,75,216,.16);
  --aurora3:rgba(52,199,89,.12); --input:rgba(255,255,255,.85);
}
@media (prefers-color-scheme:dark){
  :root:not([data-theme="light"]){
    --bg:#000; --text:#f5f5f7; --muted:#a1a1a6; --faint:#6e6e73;
    --card:rgba(28,28,30,.72); --card-solid:#1c1c1e;
    --hairline:rgba(255,255,255,.12); --accent:#2997ff;
    --green:#30d158; --amber:#ff9f0a; --red:#ff453a; --violet:#bf5af2;
    --shadow:0 20px 60px rgba(0,0,0,.55),0 2px 10px rgba(0,0,0,.4);
    --shadow-sm:0 6px 24px rgba(0,0,0,.45),0 1px 4px rgba(0,0,0,.35);
    --aurora1:rgba(41,151,255,.22); --aurora2:rgba(191,90,242,.18);
    --aurora3:rgba(48,209,88,.10); --input:rgba(28,28,30,.85);
  }
}
:root[data-theme="dark"]{
  --bg:#000; --text:#f5f5f7; --muted:#a1a1a6; --faint:#6e6e73;
  --card:rgba(28,28,30,.72); --card-solid:#1c1c1e;
  --hairline:rgba(255,255,255,.12); --accent:#2997ff;
  --green:#30d158; --amber:#ff9f0a; --red:#ff453a; --violet:#bf5af2;
  --shadow:0 20px 60px rgba(0,0,0,.55),0 2px 10px rgba(0,0,0,.4);
  --shadow-sm:0 6px 24px rgba(0,0,0,.45),0 1px 4px rgba(0,0,0,.35);
  --aurora1:rgba(41,151,255,.22); --aurora2:rgba(191,90,242,.18);
  --aurora3:rgba(48,209,88,.10); --input:rgba(28,28,30,.85);
}
*{box-sizing:border-box;margin:0;padding:0}
html{scroll-behavior:smooth}
body{
  font-family:-apple-system,BlinkMacSystemFont,"SF Pro Display",
    "Segoe UI Variable Display","Segoe UI",Inter,Roboto,
    "Helvetica Neue",Arial,sans-serif;
  background:var(--bg); color:var(--text);
  -webkit-font-smoothing:antialiased; text-rendering:optimizeLegibility;
  min-height:100vh; overflow-x:hidden;
  transition:background .5s ease,color .5s ease;
}
.aurora{position:fixed;inset:0;z-index:0;pointer-events:none;overflow:hidden}
.aurora i{position:absolute;border-radius:50%;filter:blur(90px)}
.aurora i:nth-child(1){width:60vw;height:60vw;left:-18vw;top:-28vw;background:radial-gradient(circle,var(--aurora1),transparent 65%)}
.aurora i:nth-child(2){width:52vw;height:52vw;right:-16vw;top:-10vw;background:radial-gradient(circle,var(--aurora2),transparent 65%)}
.aurora i:nth-child(3){width:44vw;height:44vw;left:30vw;bottom:-30vw;background:radial-gradient(circle,var(--aurora3),transparent 65%)}
.wrap{position:relative;z-index:1;max-width:1120px;margin:0 auto;padding:0 24px 80px}
nav{
  position:sticky;top:16px;z-index:20;margin-top:16px;
  display:flex;align-items:center;gap:14px;
  padding:10px 12px 10px 20px;border-radius:999px;
  background:var(--card);border:1px solid var(--hairline);
  backdrop-filter:blur(20px) saturate(180%);
  -webkit-backdrop-filter:blur(20px) saturate(180%);
  box-shadow:var(--shadow-sm);
}
.wordmark{font-size:19px;font-weight:700;letter-spacing:-.02em;display:flex;align-items:center;gap:9px}
.wordmark svg{width:22px;height:22px;color:var(--accent)}
nav .spacer{flex:1}
.badge{
  font-size:12px;font-weight:600;letter-spacing:.02em;
  padding:5px 12px;border-radius:999px;border:1px solid var(--hairline);
  color:var(--muted);display:inline-flex;align-items:center;gap:7px;
}
.badge .dot{width:7px;height:7px;border-radius:50%;background:var(--green)}
.badge.live{color:var(--red);border-color:var(--red)}
.badge.live .dot{background:var(--red);animation:pulse 1.6s infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.3}}
.icon-btn{
  width:38px;height:38px;border-radius:50%;border:1px solid var(--hairline);
  background:transparent;color:var(--text);cursor:pointer;
  display:grid;place-items:center;transition:transform .25s cubic-bezier(.34,1.56,.64,1),background .2s;
}
.icon-btn:hover{transform:scale(1.06)}
.icon-btn svg{width:18px;height:18px}
button:focus-visible,input:focus-visible{
  outline:2px solid var(--accent);outline-offset:2px}
.hero{text-align:center;padding:84px 0 8px}
.eyebrow{
  font-size:13px;font-weight:700;letter-spacing:.22em;
  text-transform:uppercase;color:var(--accent);margin-bottom:18px}
h1{
  font-size:clamp(44px,7.5vw,84px);line-height:1.02;font-weight:700;
  letter-spacing:-.035em;text-wrap:balance}
h1 .grad{
  background:linear-gradient(92deg,var(--accent),var(--violet));
  -webkit-background-clip:text;background-clip:text;color:transparent}
.sub{
  margin:24px auto 0;max-width:620px;font-size:clamp(17px,2.4vw,21px);
  line-height:1.5;color:var(--muted);letter-spacing:-.01em;text-wrap:balance}
.command{
  margin:48px auto 0;max-width:760px;display:flex;align-items:center;gap:8px;
  padding:8px 8px 8px 26px;border-radius:999px;
  background:var(--input);border:1px solid var(--hairline);
  backdrop-filter:blur(24px) saturate(180%);
  -webkit-backdrop-filter:blur(24px) saturate(180%);
  box-shadow:var(--shadow);
  transition:transform .35s cubic-bezier(.34,1.4,.64,1),box-shadow .35s;
}
.command:focus-within{transform:scale(1.012)}
.command input{
  flex:1;min-width:0;border:0;background:transparent;color:var(--text);
  font:inherit;font-size:19px;letter-spacing:-.01em;outline:none}
.command input::placeholder{color:var(--faint)}
.mic{
  width:44px;height:44px;flex:none;border-radius:50%;border:0;
  background:transparent;color:var(--faint);cursor:not-allowed;
  display:grid;place-items:center}
.mic svg{width:20px;height:20px}
.run{
  flex:none;border:0;cursor:pointer;border-radius:999px;
  padding:13px 28px;font:inherit;font-size:16px;font-weight:600;
  background:var(--accent);color:var(--accent-text);
  transition:transform .25s cubic-bezier(.34,1.56,.64,1),filter .2s}
.run:hover{filter:brightness(1.08);transform:scale(1.03)}
.run:active{transform:scale(.97)}
.run:disabled{opacity:.45;cursor:default;transform:none}
.hint{margin-top:16px;font-size:13.5px;color:var(--faint)}
.try{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;margin-top:22px}
.try button{
  font:inherit;font-size:13.5px;font-weight:500;cursor:pointer;
  padding:8px 16px;border-radius:999px;color:var(--muted);
  background:var(--card);border:1px solid var(--hairline);
  backdrop-filter:blur(16px) saturate(160%);
  transition:color .2s,transform .25s cubic-bezier(.34,1.56,.64,1)}
.try button:hover{color:var(--text);transform:translateY(-1px)}
.stream{max-width:760px;margin:28px auto 0;display:grid;gap:10px}
.stream>*{min-width:0}
.clause{
  display:flex;align-items:center;gap:14px;text-align:left;
  padding:16px 20px;border-radius:20px;
  background:var(--card);border:1px solid var(--hairline);
  backdrop-filter:blur(20px) saturate(180%);
  box-shadow:var(--shadow-sm);
  animation:rise .45s cubic-bezier(.22,1,.36,1) both}
@keyframes rise{from{opacity:0;transform:translateY(10px) scale(.99)}to{opacity:1;transform:none}}
.clause.pending{opacity:.62}
.clause .body{flex:1;min-width:0}
.clause .said{font-size:16.5px;font-weight:600;letter-spacing:-.01em;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.clause .does{font-size:13.5px;color:var(--muted);margin-top:2px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.stage{
  flex:none;font-size:11.5px;font-weight:700;letter-spacing:.08em;
  text-transform:uppercase;padding:6px 12px;border-radius:999px}
.stage.instant{background:rgba(52,199,89,.16);color:var(--green)}
.stage.memory{background:rgba(0,113,227,.14);color:var(--accent)}
.stage.label{background:rgba(110,75,216,.16);color:var(--violet)}
.stage.model{background:rgba(255,159,10,.18);color:var(--amber)}
.stage.declined{background:rgba(134,134,139,.18);color:var(--muted)}
.clause .ms{flex:none;font-size:13px;color:var(--faint);
  font-variant-numeric:tabular-nums;min-width:64px;text-align:right}
.clause .verdict{flex:none;font-size:12px;font-weight:700}
.verdict.confirm{color:var(--amber)} .verdict.deny{color:var(--red)}
.grid{display:grid;grid-template-columns:1.5fr 1fr;gap:20px;margin-top:64px}
.card{
  border-radius:28px;padding:30px;
  background:var(--card);border:1px solid var(--hairline);
  backdrop-filter:blur(24px) saturate(180%);
  -webkit-backdrop-filter:blur(24px) saturate(180%);
  box-shadow:var(--shadow-sm)}
.card h2{font-size:13px;font-weight:700;letter-spacing:.18em;
  text-transform:uppercase;color:var(--faint);margin-bottom:20px}
.feed{display:grid;gap:4px;min-height:120px}
.feed .empty{color:var(--faint);font-size:15px;line-height:1.55;padding:8px 0}
.event{display:flex;gap:14px;padding:13px 4px;border-bottom:1px solid var(--hairline);
  animation:rise .45s cubic-bezier(.22,1,.36,1) both}
.event:last-child{border-bottom:0}
.event .tick{flex:none;width:26px;height:26px;border-radius:50%;
  display:grid;place-items:center;margin-top:1px}
.event .tick svg{width:13px;height:13px}
.tick.done{background:rgba(52,199,89,.16);color:var(--green)}
.tick.warn{background:rgba(255,159,10,.18);color:var(--amber)}
.tick.bad{background:rgba(215,0,21,.14);color:var(--red)}
.tick.info{background:rgba(0,113,227,.14);color:var(--accent)}
.event .what{font-size:15.5px;font-weight:600;letter-spacing:-.01em}
.event .why{font-size:13.5px;color:var(--muted);margin-top:2px;line-height:1.45}
.event .when{margin-left:auto;flex:none;font-size:12.5px;color:var(--faint);
  font-variant-numeric:tabular-nums}
.stats{display:grid;grid-template-columns:1fr 1fr;gap:26px 16px}
.stat .num{font-size:40px;font-weight:700;letter-spacing:-.03em;
  font-variant-numeric:tabular-nums;line-height:1}
.stat .lbl{font-size:13px;color:var(--muted);margin-top:7px;line-height:1.4}
.rows{display:grid;gap:0}
.row{display:flex;align-items:center;gap:10px;padding:11px 0;
  border-bottom:1px solid var(--hairline);font-size:14.5px}
.row:last-child{border-bottom:0}
.row .k{color:var(--muted)} .row .v{margin-left:auto;font-weight:600;
  font-variant-numeric:tabular-nums;text-align:right}
.row .ok{color:var(--green)} .row .no{color:var(--faint)}
.bench-head{display:flex;align-items:flex-start;gap:16px}
.bench-head p{color:var(--muted);font-size:15px;line-height:1.55;max-width:520px}
.bench-btn{margin-left:auto;flex:none}
.bench-summary{display:none;gap:34px;flex-wrap:wrap;margin:26px 0 8px}
.bench-summary.show{display:flex}
.bars{display:grid;gap:7px;margin-top:20px}
.bar{display:grid;grid-template-columns:1fr auto;gap:6px 16px;align-items:center;
  font-size:13.5px}
.bar .name{color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar .val{font-variant-numeric:tabular-nums;color:var(--faint)}
.bar .track{grid-column:1/-1;height:6px;border-radius:99px;
  background:var(--hairline);overflow:hidden}
.bar .fill{display:block;height:100%;border-radius:99px;width:0;
  transition:width .9s cubic-bezier(.22,1,.36,1)}
.fill.instant{background:linear-gradient(90deg,var(--green),#34c759)}
.fill.model{background:linear-gradient(90deg,var(--amber),#ff9f0a)}
.full{grid-column:1/-1}
footer{margin-top:64px;text-align:center;color:var(--faint);
  font-size:13.5px;line-height:1.7}
.modal-veil{position:fixed;inset:0;z-index:50;display:none;
  place-items:center;padding:24px;background:rgba(0,0,0,.36);
  backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px)}
.modal-veil.show{display:grid}
.modal{width:min(440px,100%);border-radius:28px;padding:34px;
  background:var(--card-solid);border:1px solid var(--hairline);
  box-shadow:var(--shadow);animation:rise .4s cubic-bezier(.22,1,.36,1) both}
.modal h3{font-size:24px;font-weight:700;letter-spacing:-.02em}
.modal p{color:var(--muted);line-height:1.55;margin-top:12px;font-size:15.5px}
.modal .acts{display:flex;gap:10px;margin-top:28px}
.modal button{flex:1;border-radius:999px;padding:14px;font:inherit;
  font-size:15.5px;font-weight:600;cursor:pointer;border:0;
  transition:transform .25s cubic-bezier(.34,1.56,.64,1),filter .2s}
.modal button:hover{filter:brightness(1.06)}
.modal .yes{background:var(--accent);color:var(--accent-text)}
.modal .no{background:transparent;color:var(--text);
  border:1px solid var(--hairline)}
@media (max-width:820px){
  .grid{grid-template-columns:1fr}
  .hero{padding-top:56px}
  .command{padding-left:20px}
  .command input{font-size:16.5px}
  .run{padding:12px 20px}
  .card{padding:24px}
  .clause .ms{display:none}
  .stage{padding:5px 9px;font-size:10.5px}
}
@media (prefers-reduced-motion:reduce){
  *,*::before,*::after{animation-duration:.001s!important;
    transition-duration:.001s!important;scroll-behavior:auto!important}
}
</style>
</head>
<body>
<div class="aurora" aria-hidden="true"><i></i><i></i><i></i></div>
<div class="wrap">
  <nav aria-label="opendive">
    <div class="wordmark">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 5c5 0 8 3 8 8"/><path d="M20 5c-5 0-8 3-8 8"/><path d="M12 13v6"/><path d="m8.5 16 3.5 3.5L15.5 16"/></svg>
      opendive
    </div>
    <div class="spacer"></div>
    <span class="badge" id="modeBadge"><span class="dot"></span><span id="modeText">Preview</span></span>
    <button class="icon-btn" id="themeBtn" aria-label="Toggle dark mode">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M20 13.5A8.5 8.5 0 1 1 10.5 4a7 7 0 0 0 9.5 9.5Z"/></svg>
    </button>
  </nav>

  <header class="hero">
    <p class="eyebrow">Windows screen agent</p>
    <h1>Say it. It&rsquo;s <span class="grad">already done.</span></h1>
    <p class="sub">Opendive acts clause by clause while you are still
      speaking, answers most commands locally in under a millisecond,
      and only calls a free model when the screen truly needs one.</p>

    <form class="command" id="commandForm">
      <label class="sr" for="commandInput" style="position:absolute;left:-9999px">What should opendive do?</label>
      <input id="commandInput" type="text" autocomplete="off"
        placeholder="What should opendive do?" aria-label="What should opendive do?">
      <button type="button" class="mic" disabled
        title="Voice is not wired yet. Typing uses the same clause stream."
        aria-label="Voice input, not wired yet">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0"/><path d="M12 18v3"/></svg>
      </button>
      <button class="run" id="runBtn" type="submit">Run</button>
    </form>
    <p class="hint" id="modeHint">Preview mode. Routing and safety are real, execution is simulated.</p>

    <div class="try" aria-label="Example commands">
      <button type="button">open chrome and then open youtube and play lofi beats</button>
      <button type="button">scroll down a lot</button>
      <button type="button">click sign in</button>
      <button type="button">quit chrome</button>
      <button type="button">what is the total on this page</button>
    </div>

    <section class="stream" id="stream" aria-live="polite"
      aria-label="Clause routing preview"></section>
  </header>

  <main class="grid">
    <section class="card" aria-label="Activity">
      <h2>Activity</h2>
      <div class="feed" id="feed">
        <p class="empty">Nothing yet. Run a command and each clause
          lands here with the stage that answered it and how long
          it took.</p>
      </div>
    </section>

    <section class="card" aria-label="Performance">
      <h2>Performance</h2>
      <div class="stats">
        <div class="stat"><div class="num" id="stInstant">0</div>
          <div class="lbl">answered locally, no model</div></div>
        <div class="stat"><div class="num" id="stSaved">0</div>
          <div class="lbl">model calls saved</div></div>
        <div class="stat"><div class="num" id="stModel">0</div>
          <div class="lbl">sent to the model</div></div>
        <div class="stat"><div class="num" id="stMedian">&ndash;</div>
          <div class="lbl">median clause time</div></div>
      </div>
    </section>

    <section class="card" aria-label="System">
      <h2>System</h2>
      <div class="rows" id="systemRows">
        <div class="row"><span class="k">Loading</span></div>
      </div>
    </section>

    <section class="card" aria-label="Screen memory">
      <h2>Screen memory</h2>
      <div class="rows" id="memoryRows">
        <div class="row"><span class="k">Loading</span></div>
      </div>
      <p style="color:var(--muted);font-size:14px;line-height:1.55;margin-top:16px">
        The observer remembers windows, tabs and bookmarks before you
        ask, so &ldquo;open YouTube&rdquo; switches to the tab that is
        already open.</p>
    </section>

    <section class="card full" aria-label="Benchmark">
      <div class="bench-head">
        <div>
          <h2>Benchmark</h2>
          <p>27 everyday clauses against a fake model that sleeps
            1,500 ms per call, standing in for a free-tier round trip.
            The point is counting how many clauses never reach it.</p>
        </div>
        <button class="run bench-btn" id="benchBtn" type="button">Run bench</button>
      </div>
      <div class="bench-summary" id="benchSummary"></div>
      <div class="bars" id="benchBars"></div>
    </section>
  </main>

  <footer>
    Local only, served from your machine. Safety gate always on:
    destructive and spending actions ask first, credential access
    is hard denied.<br>Voice button is visual until a speech engine
    is wired into the same clause stream.
  </footer>
</div>

<div class="modal-veil" id="modalVeil" role="dialog" aria-modal="true"
  aria-labelledby="modalTitle">
  <div class="modal">
    <h3 id="modalTitle">Confirm this action?</h3>
    <p id="modalBody"></p>
    <div class="acts">
      <button class="no" id="modalNo" type="button">Cancel</button>
      <button class="yes" id="modalYes" type="button">Confirm</button>
    </div>
  </div>
</div>

<script>
"use strict";
const $ = id => document.getElementById(id);
const input = $("commandInput"), stream = $("stream"), feed = $("feed");
let feedStarted = false, pendingToken = null, debounce = null;

const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmtMs = ms => ms == null ? "–" :
  (ms < 1 ? ms.toFixed(2) + " ms" : ms < 100 ? ms.toFixed(1) + " ms"
          : Math.round(ms) + " ms");

async function post(path, body){
  const r = await fetch(path, {method:"POST",
    headers:{"Content-Type":"application/json"},
    body:JSON.stringify(body || {})});
  if(!r.ok) throw new Error(path + " " + r.status);
  return r.json();
}

function renderClauses(rows){
  stream.innerHTML = rows.map((r, i) => `
    <div class="clause ${r.pending ? "pending" : ""}"
      style="animation-delay:${i * 60}ms">
      <div class="body">
        <div class="said">${esc(r.clause)}</div>
        <div class="does">${esc(r.action)}${r.pending ? " · still listening" : ""}</div>
      </div>
      ${r.verdict !== "allow"
        ? `<span class="verdict ${esc(r.verdict)}">${r.verdict === "deny" ? "Blocked" : "Asks first"}</span>` : ""}
      <span class="stage ${esc(r.stage)}">${esc(r.stage)}</span>
      <span class="ms">${fmtMs(r.ms)}</span>
    </div>`).join("");
}

async function preview(){
  const text = input.value.trim();
  if(!text){ stream.innerHTML = ""; return; }
  try{ renderClauses((await post("/api/route", {text})).clauses); }
  catch(e){ /* server hiccup: keep last preview */ }
}
input.addEventListener("input", () => {
  clearTimeout(debounce); debounce = setTimeout(preview, 160);
});
document.querySelectorAll(".try button").forEach(b =>
  b.addEventListener("click", () => {
    input.value = b.textContent.trim(); input.focus(); preview();
  }));

const ICONS = {
  done:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m4 12.5 5 5L20 6.5"/></svg>',
  warn:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><path d="M12 5v9"/><path d="M12 18.5v.5"/></svg>',
  bad:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><path d="m6 6 12 12M18 6 6 18"/></svg>',
  info:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><path d="M12 11v6"/><path d="M12 7v.5"/></svg>'
};
function addEvent(kind, what, why, when){
  if(!feedStarted){ feed.innerHTML = ""; feedStarted = true; }
  const el = document.createElement("div");
  el.className = "event";
  el.innerHTML = `<span class="tick ${kind}">${ICONS[kind]}</span>
    <div><div class="what">${esc(what)}</div>
    ${why ? `<div class="why">${esc(why)}</div>` : ""}</div>
    ${when ? `<span class="when">${esc(when)}</span>` : ""}`;
  feed.prepend(el);
  while(feed.children.length > 14) feed.lastChild.remove();
}

function renderStats(s){
  if(!s) return;
  $("stInstant").textContent = s.instant ?? 0;
  $("stSaved").textContent = s.model_calls_saved ?? s.instant ?? 0;
  $("stModel").textContent = s.model ?? 0;
  $("stMedian").textContent = s.median_ms == null ? "–" : fmtMs(s.median_ms);
}

function showConfirm(row){
  pendingToken = row.confirm_token;
  $("modalBody").textContent =
    `“${row.clause}” needs your approval before it runs` +
    (row.action ? `: ${row.action}.` : ".") +
    (row.reason ? ` ${row.reason}.` : "");
  $("modalVeil").classList.add("show");
  $("modalYes").focus();
}
async function answerConfirm(approved){
  $("modalVeil").classList.remove("show");
  if(!pendingToken) return;
  const token = pendingToken; pendingToken = null;
  try{
    const r = await post("/api/confirm", {token, approved});
    if(r.status === "done")
      addEvent("done", r.clause, r.action + " · " + r.outcome);
    else if(r.status === "cancelled")
      addEvent("info", r.clause, "Cancelled. Nothing ran.");
    else addEvent("bad", r.clause || "Confirmation", r.reason || r.status);
  }catch(e){ addEvent("bad", "Confirmation failed", String(e)); }
  refreshStatus();
}
$("modalYes").addEventListener("click", () => answerConfirm(true));
$("modalNo").addEventListener("click", () => answerConfirm(false));
$("modalVeil").addEventListener("click", e => {
  if(e.target === e.currentTarget) answerConfirm(false);
});
document.addEventListener("keydown", e => {
  if(e.key === "Escape" && pendingToken) answerConfirm(false);
});

$("commandForm").addEventListener("submit", async e => {
  e.preventDefault();
  const text = input.value.trim();
  if(!text) return;
  const btn = $("runBtn"); btn.disabled = true; btn.textContent = "Running";
  try{
    const data = await post("/api/do", {text});
    for(const r of data.results){
      const ms = r.timings && r.timings.total_ms;
      if(r.status === "done")
        addEvent("done", r.clause,
          `${r.stage} · ${r.action || ""} · ${r.outcome || ""}`,
          fmtMs(ms));
      else if(r.status === "awaiting-confirm"){
        addEvent("warn", r.clause, "Paused for your confirmation.");
        if(r.confirm_token) showConfirm(r);
      }
      else if(r.status === "denied")
        addEvent("bad", r.clause, "Blocked by the safety gate. " + (r.reason || ""));
      else if(r.status === "needs-model")
        addEvent("warn", r.clause,
          "Needs the model, and no API key is set. Local commands still work.");
      else
        addEvent("info", r.clause, `${r.status}${r.reason ? " · " + r.reason : ""}`,
          fmtMs(ms));
    }
    renderStats(data.stats);
  }catch(err){ addEvent("bad", "Could not run", String(err)); }
  btn.disabled = false; btn.textContent = "Run";
});

$("benchBtn").addEventListener("click", async () => {
  const btn = $("benchBtn"); btn.disabled = true; btn.textContent = "Running";
  try{
    const b = await post("/api/bench", {model_ms:1500});
    const sum = $("benchSummary");
    sum.classList.add("show");
    sum.innerHTML = `
      <div class="stat"><div class="num">${b.instant}/${b.clauses}</div>
        <div class="lbl">answered locally</div></div>
      <div class="stat"><div class="num">${fmtMs(b.median_ms)}</div>
        <div class="lbl">median instant clause</div></div>
      <div class="stat"><div class="num">${b.model}</div>
        <div class="lbl">model calls</div></div>
      <div class="stat"><div class="num">${b.saved_s}s</div>
        <div class="lbl">not spent waiting, at 1,500 ms a call</div></div>`;
    const maxLog = Math.log10(Math.max(b.model_ms, 1));
    $("benchBars").innerHTML = b.rows.map(r => {
      const shown = r.stage === "model" ? b.model_ms : Math.max(r.ms, .01);
      const pct = Math.max(2, Math.log10(shown + 1) / (maxLog + .3) * 100);
      return `<div class="bar"><span class="name">${esc(r.clause)}</span>
        <span class="val">${r.stage === "model" ? "model · 1,500 ms" : fmtMs(r.ms)}</span>
        <span class="track"><span class="fill ${esc(r.stage)}"
          data-w="${pct}"></span></span></div>`;
    }).join("");
    requestAnimationFrame(() => requestAnimationFrame(() =>
      document.querySelectorAll(".fill").forEach(f =>
        f.style.width = f.dataset.w + "%")));
  }catch(err){ addEvent("bad", "Bench failed", String(err)); }
  btn.disabled = false; btn.textContent = "Run bench";
});

async function refreshStatus(){
  try{
    const s = await (await fetch("/api/status")).json();
    const live = s.mode === "live";
    $("modeBadge").classList.toggle("live", live);
    $("modeText").textContent = live ? "Live · real input" : "Preview";
    $("modeHint").textContent = live
      ? "Live mode. Actions run on this Windows machine. Safety confirmations still ask first."
      : "Preview mode. Routing and safety are real, execution is simulated.";
    const row = (k, v, cls) =>
      `<div class="row"><span class="k">${esc(k)}</span>
       <span class="v ${cls || ""}">${esc(v)}</span></div>`;
    $("systemRows").innerHTML =
      row("Mode", live ? "Live" : "Preview") +
      row("Platform", s.platform) +
      row("Provider", s.provider) +
      row("Model", s.model) +
      row("API key", s.key_set ? "Set" : "Missing, local only",
          s.key_set ? "ok" : "no") +
      s.modules.map(m => row(m.why, m.installed ? "Installed" : "Not installed",
          m.installed ? "ok" : "no")).join("");
    const kinds = Object.entries(s.memory || {});
    $("memoryRows").innerHTML = kinds.length
      ? kinds.map(([k, v]) => row(k, v)).join("")
      : row("Entries", "none yet", "no");
    renderStats(s.stats);
  }catch(e){ /* keep last status */ }
}
$("themeBtn").addEventListener("click", () => {
  const root = document.documentElement;
  const dark = root.dataset.theme === "dark" ||
    (!root.dataset.theme &&
     matchMedia("(prefers-color-scheme: dark)").matches);
  root.dataset.theme = dark ? "light" : "dark";
});
refreshStatus();
input.focus();
</script>
</body>
</html>
"""
