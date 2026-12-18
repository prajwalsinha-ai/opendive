---
name: canopy-agent
description: Always-on Windows screen agent with screen memory and streaming clause execution on free Gemini or OpenRouter keys. Use when building or extending a voice/text desktop agent that must feel fast on free-tier models.
---

# Canopy agent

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
