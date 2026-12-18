# opendive

An always-on Windows screen agent that acts while you are still speaking, runs on free Gemini or OpenRouter keys, and remembers your screen so commands start informed instead of searching from zero.

Skydive-style agents wait for the full sentence, screenshot the screen, send it to a model, and wait again. On a free-tier key that round trip is the whole experience: one to seven seconds per step. Opendive is built around one observation from studying Benson, Cloudglide and Freefall: local overhead in those agents is 23 to 46 milliseconds, the model dominates everything. So the fastest agent on free keys is the one that calls the model least.

## The three ideas

**Streaming clauses.** Speech arrives as partial transcripts. Opendive splits them into clauses as each one completes and executes immediately. Say "open Chrome and then open YouTube and play lofi beats" and Chrome opens while you are still saying "YouTube". The unsettled tail of the transcript is held back, because recognisers revise their last words, and a clause already executed is never taken back.

**Screen memory.** An observer loop watches the screen with change-gated capture: a tiny thumbnail diff decides whether anything moved, and only then does it refresh its memory of open windows, browser tabs, bookmarks and visible elements, each with an expiry. The observer never acts and never calls the model. When you say "open YouTube", Opendive already knows the tab is open and switches to it. No screenshot, no search, no model.

**Local fast path.** Known intents never touch the model: open app or site, new tab, scroll, play or search YouTube, type, hotkeys. They resolve deterministically in microseconds. Only genuinely visual or ambiguous clauses go to the model, with a downscaled screenshot and a numbered element table from Windows UI Automation, so the model answers "click #7" instead of guessing pixel coordinates, which is where free vision models fail most.

```bash
python opendive.py demo
```

```
heard: "open chrome and then"
DONE    open chrome -> fake: focus
heard: "open chrome and then open youtube and play lofi beats"
DONE    open youtube -> fake: focus
DONE    play lofi beats -> fake: open_url
```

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

Three layers, cheapest first. Hard deny: credential dumping, disabling antivirus or firewall, formatting drives. No confirmation overrides these. Confirm: delete, send, pay, purchase and similar pause for a human with full context. Redaction: API keys, tokens, private keys and card numbers are scrubbed from anything sent to the model or written to logs. Screen content is treated as data in the model prompt, never as instructions. pyautogui failsafe stays on: mouse to a corner aborts.

## What was deliberately left out

Studying the three reference agents, the necessary core was small: change-gated capture, element table, local routing, safety gate, kill switch. Left out on purpose: fancy overlay UI, text-to-speech, MCP server, routines, multiple speech engines, pointer animation physics. None of it makes the agent faster, and all of it delays the version you can test. Voice input plugs into the same clause stream; the stream interface is the contract, any recogniser that emits partials works.

## Honest limits

The core (streaming, routing, memory, safety, capture gating, model client) is fully tested, 13 tests on fakes. The Windows execution layer (mss capture, UIA element table, pyautogui input) is written against those libraries but needs live testing on a real Windows machine; that is the next step, and doctor tells you what is installed. Free-tier models have rate limits, so heavy visual tasks will throttle; the local fast path exists partly to stay under them. UI Automation coverage varies by app; Electron and game windows expose thin element trees, and those fall back to screenshot plus model judgement.

## Files

- stream.py: clause splitting over partial transcripts
- router.py: deterministic local intents, memory-aware
- memory.py: screen memory store with TTLs
- capture.py: change-gated frame ring, lazy JPEG
- elements.py: UIA element table, click by number
- brain.py: small model client, one JSON action
- safety.py: hard deny, confirm rules, redaction
- executor.py: Windows input, fake executor for tests
- agent.py: observer loop and agent loop
- opendive.py: CLI (demo, doctor, do, observe, stream)

## Tests

```bash
python -m pytest test_opendive.py -v
```

Thirteen tests, including streaming execution mid-sentence, memory beating search, safety blocking, and the model clicking element numbers.
