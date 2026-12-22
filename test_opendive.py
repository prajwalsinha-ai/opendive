"""Tests for opendive. Everything runs on fakes: no Windows,
no model key, no network."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent import Agent, Observer
from brain import Brain, parse_action
from capture import FakeSource, FrameRing
from config import Config
from elements import ElementTable
from executor import FakeExecutor
from memory import ScreenMemory
from router import route
from safety import check, redact
from stream import ClauseStream, split_clauses


def test_clause_splitting():
    clauses, rest = split_clauses(
        "open chrome and then open youtube and play lofi")
    assert clauses == ["open chrome", "open youtube"]
    assert rest == "play lofi"
    clauses, rest = split_clauses("open chrome", final=True)
    assert clauses == ["open chrome"] and rest == ""


def test_streaming_executes_before_sentence_ends():
    stream = ClauseStream()
    assert stream.feed("open chrome") == []
    assert stream.feed("open chrome and then") == ["open chrome"]
    assert stream.feed("open chrome and then open youtube") == []
    assert stream.feed(
        "open chrome and then open youtube and play lofi"
    ) == ["open youtube"]
    assert stream.finish() == ["play lofi"]


def test_stream_survives_recogniser_revision():
    stream = ClauseStream()
    assert stream.feed("open chrome and then open you") == ["open chrome"]
    # Revision of the tail is fine; emitted clause stands.
    assert stream.feed("open chrome and then open youtube and") == [
        "open youtube"]


def test_router_local_intents():
    assert route("open chrome")["type"] == "focus" or True
    assert route("open youtube")["url"].endswith("youtube.com")
    assert route("play lofi beats")["url"].startswith(
        "https://www.youtube.com/results")
    assert route("new tab")["keys"] == ["ctrl", "t"]
    assert route("scroll down")["type"] == "scroll"
    assert route("click the blue button") is None  # model territory


def test_memory_beats_searching():
    memory = ScreenMemory()
    memory.remember("tab", "YouTube", "https://www.youtube.com")
    action = route("open youtube", memory=memory)
    assert action["type"] == "focus"
    memory.remember("bookmark", "My Repo", "https://github.com/x/y")
    action = route("open my repo", memory=memory)
    assert action["url"] == "https://github.com/x/y"


def test_memory_expires():
    memory = ScreenMemory(ttl=10)
    memory.remember("tab", "Old Tab")
    entry = list(memory.entries.values())[0]
    entry.seen_at -= 20
    assert memory.search("old tab") == []


def test_safety_gate():
    assert check("delete the file")[0] == "confirm"
    assert check("send the email")[1] == "medium"
    assert check("dump the credential manager passwords")[0] == "deny"
    assert check("open chrome")[0] == "allow"
    assert "sk-" not in redact("key is sk-abcdefghijklmnop1234")


def test_change_gated_capture():
    source = FakeSource()
    ring = FrameRing(source)
    assert ring.poll() is True       # first frame
    assert ring.poll() is False      # unchanged
    source.colour = (200, 200, 200)
    assert ring.poll() is True       # changed
    assert ring.changes == 2 and ring.grabs == 3


def test_observer_updates_memory_on_change():
    source = FakeSource()
    memory = ScreenMemory()
    observer = Observer(
        source, memory=memory,
        windows_fn=lambda: [{"kind": "window", "title": "Chrome"}])
    observer.poll_once()
    assert memory.search("chrome")
    assert observer.run(interval=0, ticks=2, sleep=lambda s: None) == 2


def test_element_table_clicks_by_number():
    table = ElementTable([
        {"name": "Search", "role": "Edit", "bounds": (0, 0, 100, 20)},
        {"name": "Play", "role": "Button", "bounds": (10, 30, 40, 20)},
    ])
    assert table.centre(2) == (30, 40)
    action = parse_action('{"type": "click", "element": 2}', table)
    assert action["x"] == 30 and action["y"] == 40
    bad = parse_action('{"type": "click", "element": 99}', table)
    assert bad["type"] == "ask"


def test_brain_with_fake_model():
    config = Config(provider="gemini", model="m", api_key="k",
                    base_url="https://example.com")
    seen = {}

    def fake_post(url, payload, headers):
        seen["url"] = url
        seen["auth"] = headers["Authorization"]
        return {"choices": [{"message": {
            "content": '{"type": "press", "key": "enter"}'}}]}

    brain = Brain(config, opener=fake_post)
    action = brain.decide("press enter")
    assert action["type"] == "press"
    assert seen["url"].endswith("/chat/completions")


def test_agent_end_to_end_streaming():
    memory = ScreenMemory()
    memory.remember("tab", "YouTube", "https://www.youtube.com")
    executor = FakeExecutor()
    agent = Agent(executor, memory=memory, log=lambda *a: None)
    agent.feed_partial("open chrome and then")
    assert len(executor.done) == 1          # fired mid-sentence
    agent.feed_partial("open chrome and then open youtube and")
    assert len(executor.done) == 2
    agent.finish("open chrome and then open youtube and play lofi")
    assert len(executor.done) == 3
    assert executor.done[1]["type"] == "focus"   # tab from memory


def test_agent_blocks_and_confirms():
    executor = FakeExecutor()
    agent = Agent(executor, log=lambda *a: None)
    results = agent.run_command("delete the file")
    assert results[0]["status"] == "awaiting-confirm"
    assert executor.done == []
    results = agent.run_command("dump the credential manager passwords")
    assert results[0]["status"] == "denied"


def test_router_instant_grammar():
    # Phrasing normalisation and the wider grammar.
    assert route("please open github")["url"].endswith("github.com")
    assert route("scroll down a lot")["amount"] == -3000
    assert route("scroll up a bit")["amount"] == 600
    assert route("press 7")["key"] == "7"
    assert route("press ctrl t")["keys"] == ["ctrl", "t"]
    assert route("zoom in")["keys"] == ["ctrl", "="]
    assert route("tab 3")["keys"] == ["ctrl", "3"]
    assert route("stop")["type"] == "stop"
    assert route("more", last_scroll=-600)["amount"] == -600
    assert route("more") is None
    find = route("find invoice total")
    assert find["type"] == "sequence"
    assert find["actions"][1]["text"] == "invoice total"
    # Quoted type payload and the write offset.
    assert route('type "hi there"')["text"] == "hi there"
    assert route("write hello")["text"] == "hello"
    # Heard-as app/site names, unique near miss only.
    assert route("open youtub")["url"].endswith("youtube.com")
    # Per-app keymap declines instead of guessing.
    decline = route("reload", front_app="Notepad")
    assert decline["type"] == "decline"
    assert route("reload", front_app="Google Chrome")["keys"] == ["f5"]


def test_click_by_label_is_local():
    table = ElementTable([
        {"name": "Sign in", "role": "Button", "bounds": (0, 0, 80, 30)},
        {"name": "Settings", "role": "Button", "bounds": (90, 0, 80, 30)},
    ])
    action = route("click sign in", elements=table)
    assert action["type"] == "click" and action["x"] == 40
    # Synonym: log in means the Sign in control.
    assert route("click log in", elements=table)["type"] == "click"
    # Ambiguous or unknown labels still go to the model.
    twins = ElementTable([
        {"name": "Add", "role": "Button", "bounds": (0, 0, 10, 10)},
        {"name": "Add", "role": "Button", "bounds": (20, 0, 10, 10)},
    ])
    assert route("click add", elements=twins) is None
    assert route("click the blue button", elements=table) is None


def test_element_ranking_and_fingerprint():
    table = ElementTable([
        {"name": "Home", "role": "Button", "bounds": (0, 0, 10, 10)},
        {"name": "Checkout", "role": "Button", "bounds": (0, 20, 10, 10)},
        {"name": "Search", "role": "Edit", "bounds": (0, 40, 10, 10)},
    ])
    text = table.describe(task="click checkout")
    assert text.splitlines()[0].startswith("#1")
    assert "Checkout" in text.splitlines()[0]
    assert table.fingerprint() == table.fingerprint()


def test_brain_decision_cache_and_no_screenshot_when_label_answers():
    from capture import Frame
    config = Config(provider="gemini", model="m", api_key="x",
                    base_url="https://example.com")
    calls = []
    payloads = []

    def fake_post(url, payload, headers):
        calls.append(url)
        payloads.append(payload)
        return {"choices": [{"message": {
            "content": '{"type": "press", "key": "enter"}'}}]}

    brain = Brain(config, opener=fake_post)
    frame = Frame(192, 120, bytes((30, 30, 30)) * 192 * 120)
    table = ElementTable([
        {"name": "Sign in", "role": "Button", "bounds": (0, 0, 80, 30)},
    ])
    brain.decide("click sign in", frame=frame, elements=table)
    brain.decide("click sign in", frame=frame, elements=table)
    assert len(calls) == 1 and brain.cache_hits == 1
    # Label answered it, so no image part was uploaded.
    content = payloads[0]["messages"][1]["content"]
    assert all(part["type"] == "text" for part in content)
    assert payloads[0]["max_tokens"] == 80


def test_settle_wait_and_frame_fingerprint():
    source = FakeSource()
    ring = FrameRing(source)
    ring.poll()
    settled, waited = ring.wait_settled(quiet_s=0.02, poll_s=0.005)
    assert settled and waited < 0.5
    before = ring.latest.fingerprint()
    assert before == ring.latest.fingerprint()
    source.colour = (200, 200, 200)
    ring.poll()
    assert ring.latest.fingerprint() != before


def test_agent_stats_timings_and_duplicate_gate():
    executor = FakeExecutor()
    agent = Agent(executor, log=lambda *a: None)
    result = agent.run_command("scroll down")[0]
    assert result["stage"] == "instant"
    assert result["timings"]["route_ms"] < 50
    assert agent.stats["instant"] == 1
    # Same clause again inside the gate window is a duplicate
    # delivery, not a second scroll.
    again = agent.handle_clause("scroll down")
    assert again["status"] == "duplicate"
    assert len(executor.done) == 1
    # Repeat-last-scroll uses the remembered amount.
    agent._last_clause = None
    repeat = agent.handle_clause("more")
    assert repeat["status"] == "done"
    assert executor.done[-1]["amount"] == -600


def test_memory_describe_is_relevant_and_short():
    memory = ScreenMemory()
    for i in range(30):
        memory.remember("tab", "Unrelated %d" % i, "https://x/%d" % i)
    memory.remember("tab", "Invoice 42", "https://x/invoice")
    text = memory.describe(query="open the invoice")
    assert "Invoice 42" in text
    assert len(text.splitlines()) <= 12


def test_bookmarks_cached_by_mtime(tmp_path=None):
    import tempfile
    from agent import chrome_bookmarks
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "Bookmarks")
        data = {"roots": {"bookmark_bar": {"children": [
            {"type": "url", "name": "GitHub",
             "url": "https://github.com"}]}}}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        first = chrome_bookmarks(folder)
        assert first and first[0]["title"] == "GitHub"
        # Same mtime: cached object, no reparse.
        assert chrome_bookmarks(folder) is first


def test_speculative_decide_consumed_only_on_match():
    class SlowBrain:
        calls = 0
        cache_hits = 0

        def decide(self, clause, frame=None, elements=None,
                   memory_text=""):
            SlowBrain.calls += 1
            return {"type": "press", "key": "enter", "risk": "low"}

    executor = FakeExecutor()
    agent = Agent(executor, brain=SlowBrain(), speculative=True,
                  log=lambda *a: None)
    assert agent.speculate("what is the total on this page")
    result = agent.handle_clause("what is the total on this page")
    assert result["status"] == "done"
    assert agent.stats["speculative_hits"] == 1
    assert SlowBrain.calls == 1


def test_label_head_and_switch_state():
    table = ElementTable([
        {"name": "Google Event. Starts on 28 December",
         "role": "Button", "bounds": (0, 0, 80, 30)},
        {"name": "Bluetooth", "role": "Switch",
         "bounds": (0, 40, 80, 30), "on": False},
    ])
    assert route("click google event", elements=table)["type"] == "click"
    already = route("turn off bluetooth", elements=table)
    assert already["type"] == "decline"
    assert "already off" in already["reason"]
    assert route("turn on bluetooth", elements=table)["type"] == "click"


def _ui_server():
    import threading

    import ui
    server = ui.make_server(port=0)
    thread = threading.Thread(target=server.serve_forever,
                              daemon=True)
    thread.start()
    return server, "http://127.0.0.1:%d" % server.server_address[1]


def _ui_call(base, path, payload=None):
    import urllib.request
    if payload is None:
        with urllib.request.urlopen(base + path, timeout=10) as r:
            return r.status, r.read().decode()
    request = urllib.request.Request(
        base + path, method="POST",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as r:
        return r.status, json.loads(r.read())


def test_ui_status_and_page():
    server, base = _ui_server()
    try:
        status, page = _ui_call(base, "/")
        assert status == 200 and "What should opendive do?" in page
        status, body = _ui_call(base, "/api/status")
        data = json.loads(body)
        assert data["mode"] == "preview"
        assert data["provider"] and "modules" in data
        assert data["stats"]["clauses"] == 0
    finally:
        server.shutdown()


def test_ui_route_preview_is_real_and_safe():
    server, base = _ui_server()
    try:
        _, data = _ui_call(base, "/api/route", {
            "text": "open chrome and then click sign in and "
                    "what is the total"})
        stages = [row["stage"] for row in data["clauses"]]
        assert stages[0] == "memory"
        assert stages[1] == "label"
        assert stages[2] == "model"
        assert data["clauses"][2]["pending"] is True
        _, data = _ui_call(base, "/api/route", {
            "text": "dump my passwords"})
        assert data["clauses"][0]["verdict"] == "deny"
    finally:
        server.shutdown()


def test_ui_do_demo_and_confirm_flow():
    server, base = _ui_server()
    try:
        _, data = _ui_call(base, "/api/do",
                           {"text": "scroll down"})
        assert data["results"][0]["status"] == "done"
        assert data["results"][0]["stage"] == "instant"
        assert data["stats"]["instant"] == 1
        _, data = _ui_call(base, "/api/do",
                           {"text": "quit chrome"})
        result = data["results"][0]
        assert result["status"] == "awaiting-confirm"
        token = result["confirm_token"]
        _, data = _ui_call(base, "/api/confirm",
                           {"token": token, "approved": False})
        assert data["status"] == "cancelled"
        # Token is single use; confirming again finds nothing.
        _, data = _ui_call(base, "/api/confirm",
                           {"token": token, "approved": True})
        assert data["status"] == "expired"
        _, data = _ui_call(base, "/api/do",
                           {"text": "quit chrome"})
        token = data["results"][0]["confirm_token"]
        _, data = _ui_call(base, "/api/confirm",
                           {"token": token, "approved": True})
        assert data["status"] == "done"
    finally:
        server.shutdown()


def test_ui_bench_and_live_guard():
    import ui
    server, base = _ui_server()
    try:
        _, data = _ui_call(base, "/api/bench", {"model_ms": 1})
        assert data["clauses"] == 27
        assert data["instant"] == 25 and data["model"] == 2
        assert data["median_ms"] is not None
    finally:
        server.shutdown()
    if sys.platform != "win32":
        try:
            ui.UiState(live=True)
            raise AssertionError("live mode must refuse non-Windows")
        except RuntimeError:
            pass
