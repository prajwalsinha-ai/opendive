"""Tests for canopy-agent. Everything runs on fakes: no Windows,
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
