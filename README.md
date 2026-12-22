# opendive

An always-on Windows screen agent that acts while you are still speaking, runs on free Gemini or OpenRouter keys, and remembers your screen so commands start informed instead of searching from zero.

Skydive-style agents wait for the full sentence, screenshot the screen, send it to a model, and wait again. On a free-tier key that round trip is the whole experience: one to seven seconds per step. Opendive is built around one observation from studying Benson, Cloudglide, Freefall and Skyfall: local overhead in those agents is milliseconds, the model dominates everything. So the fastest agent on free keys is the one that calls the model least, and when it must call, sends the smallest useful payload over an already warm connection.

## The decision cascade

Cheapest decision first, each stage only runs if the one before it cannot answer:

1. **Instant grammar.** Phrasing is normalised first (polite openings, filler, punctuation), then matched against a fixed grammar: open, scroll with amount words, press a key or combo, tabs by number, zoom, find on page, search a named site by URL template, type, copy, paste, save, stop, repeat the last scroll. Commands map through a per-app keymap, and when the front app has nothing to do that with, the agent declines plainly instead of paying for a model call that can only guess. Speech near-misses for app and site names resolve locally when one candidate is strictly closest.
2. **Screen memory.** An observer loop watches with change-gated capture: a tiny thumbnail diff decides whether anything moved, and only then does it refresh its memory of open windows, tabs and bookmarks, each with an expiry. Bookmarks are re-parsed only when the profile file changes. "Open YouTube" switches to the tab that is already open. No screenshot, no search, no model.
3. **Label matching.** A click whose label matches exactly one visible element, including same-meaning words like sign in and log in, resolves locally from the UI Automation tree. Ambiguous labels are never guessed; they fall through.
4. **The model, kept small and warm.** Only genuinely visual or ambiguous clauses reach it. The element list is ranked for the request and capped, memory in the prompt is only the relevant entries, the screenshot is left out entirely when an element label already answers the request, output is capped at 80 tokens, the HTTPS connection is kept alive and warmed at startup, and a decision on an unchanged screen is cached by screen and element fingerprint and reused instead of re-asked.

**Streaming clauses** sit across all of it. Speech arrives as partial transcripts, clauses execute as each one completes, and "open Chrome" fires while you are still saying "and then open YouTube". The unsettled tail is held back because recognisers revise their last words. An optional speculative decide can start on a stable tail clause while you finish speaking, and is used only if the final clause and the screen fingerprint still match. After an action, the agent waits for the screen to settle, polling the thumbnail for a quiet window with a hard timeout, instead of sleeping a fixed guess.

Every clause records stage timings (route, model, execution, settle) and which stage answered, so speed work is measured, not guessed.

```bash
python opendive.py ui
python opendive.py demo
python opendive.py bench
```

The bench runs 27 everyday clauses against a fake brain that sleeps 1500 ms per call, standing in for a free-tier round trip. Measured on the development machine: 25 of 27 clauses answered by the instant stage, median 0.04 ms, slowest under 3 ms; 2 model calls. At 1500 ms per call that is about 37 seconds not spent waiting on this set. The fake latency is an input, not a measurement of any real provider; run it with your own number using --model-ms.

## The UI

```bash
python opendive.py ui            # preview, safe on any machine
python opendive.py ui --live     # real Windows input
python opendive.py ui --port 9000 --no-open
```

A local web page served by the Python standard library, no extra dependencies and no build step. Frosted glass, dark and light mode, a floating command bar. Typing runs the real clause splitter, router and safety gate live, so each clause shows which stage would answer it (instant, memory, label or model) and how long that took. Run executes through the real agent and lands in an activity feed with timings; performance, system and screen memory panels read real state; the bench panel runs the real benchmark and draws it.

Default mode is preview: routing and safety are real, execution is simulated with the fake executor, so it is safe anywhere. Live mode is opt-in, Windows only, badged red in the page, and destructive or spending actions still pause for a confirmation dialog in the UI. The microphone button is visual until a speech engine is wired into the same clause stream; typing already uses that stream.

## Run it on Windows

```bash
pip install -r requirements.txt
set GEMINI_API_KEY=your-free-key
python opendive.py doctor
python opendive.py do "open chrome and then open youtube and play lofi beats"
python opendive.py observe --seconds 30
```

OpenRouter instead: set OPENROUTER_API_KEY and OPENDIVE_PROVIDER=openrouter. Any OpenAI-compatible endpoint works via OPENDIVE_BASE_URL and OPENDIVE_MODEL. Without a key, local commands still work; only visual clauses need the model.

## Safety

Three layers, cheapest first. Hard deny: credential dumping, disabling antivirus or firewall, formatting drives. No confirmation overrides these. Confirm: delete, send, pay, purchase, close window, quit an app and similar pause for a human with full context. Redaction: API keys, tokens, private keys and card numbers are scrubbed from anything sent to the model or written to logs. Screen content is treated as data in the model prompt, never as instructions. pyautogui failsafe stays on: mouse to a corner aborts. Speed never overrides the gate: cached and speculative decisions pass through the same checks as fresh ones.

## Credit and what was left out

The cascade shape, instant grammar with per-app keymap and decline instead of guessing, candidate ranking with synonym groups, vision caching by screenshot fingerprint, settle waiting, speculative decide on partials and stage timings were studied in Skyfall (github.com/PycKamil/skyfall, MIT), a local-first macOS agent. The implementations here are original and Windows-shaped; Skyfall's local model, Core AI runtime and macOS accessibility layer do not transfer to a free-key Windows agent, and its multi-call router plus safety plus verify chain would burn free-tier rate limits, so opendive collapses that into one structured call with deterministic gates around it.

Left out on purpose: text-to-speech, MCP server, routines, multiple speech engines, pointer animation physics. None of it makes the agent faster. The UI is a local page rather than a native overlay for the same reason: it adds no dependencies and nothing to the decision path. Voice input plugs into the same clause stream; the stream interface is the contract, any recogniser that emits partials works.

## Honest limits

The core (streaming, routing, memory, safety, capture gating, model client, caching, bench, UI endpoints) is fully tested, 27 tests on fakes. The UI live mode drives the same Windows execution layer, so it shares that layer's limit: written against the libraries, still needs live testing on a real Windows machine. The Windows execution layer (mss capture, UIA element table, pyautogui input) is written against those libraries but needs live testing on a real Windows machine; that is the next step, and doctor tells you what is installed. Free-tier models have rate limits, so heavy visual tasks will throttle; the instant stage exists partly to stay under them. UI Automation coverage varies by app; Electron and game windows expose thin element trees, and those fall back to screenshot plus model judgement. The decision cache assumes an unchanged fingerprint means an unchanged screen; a screen that changes below thumbnail resolution could reuse a stale action for up to 30 seconds, which is why the safety gate still runs on cached actions.

## Files

- stream.py: clause splitting over partial transcripts
- router.py: instant grammar, per-app keymap, memory and label aware
- memory.py: screen memory store with TTLs, relevant-only prompt form
- capture.py: change-gated frame ring, lazy cached JPEG, settle wait
- elements.py: UIA element table, candidate ranking, label matching
- brain.py: warm kept-alive model client, decision cache, one JSON action
- safety.py: hard deny, confirm rules, redaction
- executor.py: Windows input, sequences, fake executor for tests
- agent.py: observer loop, agent loop, stage timings, speculation
- bench.py: instant stage versus fake model benchmark
- ui.py: premium local web UI, stdlib server, preview and live modes
- opendive.py: CLI (demo, doctor, do, observe, stream, bench, ui)

## Tests

```bash
python -m pytest test_opendive.py -v
```

Twenty-seven tests, including streaming execution mid-sentence, the instant grammar, click by label without a model, decision caching, settle waiting, duplicate clause gating, memory beating search, safety blocking, the model clicking element numbers, and the UI status, route, do, confirm, bench and live-mode guard endpoints.
