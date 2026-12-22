---
name: opendive
description: Always-on Windows screen agent with screen memory and streaming clause execution on free Gemini or OpenRouter keys. Use when building or extending a voice/text desktop agent that must feel fast on free-tier models.
---

# Opendive agent

Speed on free keys comes from not calling the model. The
model round trip is one to seven seconds; local routing is
microseconds.

## Design rules

- Route deterministically first: open app/site, tabs, scroll,
  media, search. Model only for visual or ambiguous clauses.
- Execute clauses as they complete in the transcript. Never
  wait for the full sentence, never emit the unsettled tail.
- Keep screen memory fresh with a change-gated observer:
  windows, tabs, bookmarks, elements, all with TTLs. Commands
  resolve against memory before searching or asking a model.
- The model clicks element numbers from the UIA table, never
  raw pixels. Free vision models miss coordinates; the OS
  knows exact bounds.
- Safety in layers: hard-deny credential access, confirm
  destructive/spending actions with full context, redact
  secrets from anything leaving the machine, kill switch
  always live.
- The observer never acts and never calls the model. Watching
  and acting are separate loops with separate permissions.
- Screenshot small (1024px, JPEG 70), prompt short and static.
  Every token and pixel is latency on a free tier.
- Cheapest decision first: instant grammar with per-app
  keymap and decline instead of guessing, then screen
  memory, then unique label matching, then one small model
  call. Never a router call plus a decide call plus a verify
  call on a free tier; collapse them and gate deterministically.
- Rank elements for the request and cap the prompt; leave
  the screenshot out when a label already answers; cap
  output tokens hard; keep the connection warm and alive;
  cache decisions by screen fingerprint.
- Wait for the screen to settle, never sleep a fixed guess.
  Record stage timings on every clause so speed work is
  measured. Tag everyday commands that must never reach the
  model and regression-test them with a fake brain bench.

- A premium UI needs no framework: one stdlib http.server page,
  wired to the real router, agent, safety gate and bench.
  Preview mode with a fake executor is the safe default; live
  input is opt-in, badged, and confirmations surface in the UI
  with single-use tokens. Never let the page bypass the gate.
