"""Local fast-path router: known intents never touch the model.

The model round trip is the slow part of every screen agent,
one to seven seconds depending on provider. "Open Chrome" does
not need a vision model. This router recognises the common
intents deterministically and turns them into actions in
microseconds. Only genuinely visual or ambiguous clauses fall
through to the model.

Screen memory is consulted first: "open YouTube" switches to
the already-open tab when memory knows one, else opens the
bookmark, else opens the site.
"""

import re
from urllib.parse import quote_plus

SITES = {
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "instagram": "https://www.instagram.com",
    "linkedin": "https://www.linkedin.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "whatsapp": "https://web.whatsapp.com",
    "spotify": "https://open.spotify.com",
    "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.in",
    "reddit": "https://www.reddit.com",
}

APPS = {
    "chrome": "chrome", "google chrome": "chrome",
    "edge": "msedge", "firefox": "firefox",
    "notepad": "notepad", "calculator": "calc",
    "file explorer": "explorer", "explorer": "explorer",
    "settings": "ms-settings:", "terminal": "wt",
    "command prompt": "cmd", "powershell": "powershell",
    "vs code": "code", "vscode": "code",
    "word": "winword", "excel": "excel", "powerpoint": "powerpnt",
    "paint": "mspaint", "task manager": "taskmgr",
    "spotify app": "spotify", "discord": "discord",
    "telegram": "telegram", "whatsapp app": "whatsapp",
}


def route(clause, memory=None):
    """Return an action dict, or None to fall through to model."""
    text = clause.strip().lower().strip(".")

    # Media: play/search on YouTube
    match = re.match(r"(?:play|search(?: for)?|find)\s+(.+?)(?:\s+on youtube)?$", text)
    if match and ("youtube" in text or text.startswith("play")):
        query = match.group(1).replace(" on youtube", "").strip()
        return {"type": "open_url", "risk": "low",
                "url": "https://www.youtube.com/results?search_query="
                       + quote_plus(query),
                "reason": "youtube search: %s" % query}

    # Open X
    match = re.match(r"(?:open|launch|start|go to|switch to)\s+(.+)$", text)
    if match:
        target = match.group(1).strip()
        if memory is not None:
            hits = memory.search(target, kinds=("tab", "window"))
            if hits:
                return {"type": "focus", "risk": "low",
                        "title": hits[0].title,
                        "reason": "already open: %s" % hits[0].title}
            hits = memory.search(target, kinds=("bookmark",))
            if hits and hits[0].detail.startswith("http"):
                return {"type": "open_url", "risk": "low",
                        "url": hits[0].detail,
                        "reason": "bookmark: %s" % hits[0].title}
        if target in SITES:
            return {"type": "open_url", "risk": "low",
                    "url": SITES[target], "reason": "site: %s" % target}
        if target in APPS:
            return {"type": "open_app", "risk": "low",
                    "app": APPS[target], "reason": "app: %s" % target}
        if "." in target and " " not in target:
            url = target if target.startswith("http") else "https://" + target
            return {"type": "open_url", "risk": "low", "url": url,
                    "reason": "url: %s" % target}
        return None  # unknown target: let the model look

    # Browser and window basics
    simple = {
        "new tab": {"type": "hotkey", "keys": ["ctrl", "t"]},
        "close tab": {"type": "hotkey", "keys": ["ctrl", "w"]},
        "next tab": {"type": "hotkey", "keys": ["ctrl", "tab"]},
        "previous tab": {"type": "hotkey", "keys": ["ctrl", "shift", "tab"]},
        "refresh": {"type": "hotkey", "keys": ["f5"]},
        "reload": {"type": "hotkey", "keys": ["f5"]},
        "go back": {"type": "hotkey", "keys": ["alt", "left"]},
        "scroll down": {"type": "scroll", "amount": -600},
        "scroll up": {"type": "scroll", "amount": 600},
        "pause": {"type": "press", "key": "space"},
        "play": {"type": "press", "key": "space"},
        "fullscreen": {"type": "press", "key": "f"},
        "mute": {"type": "press", "key": "m"},
        "copy": {"type": "hotkey", "keys": ["ctrl", "c"]},
        "paste": {"type": "hotkey", "keys": ["ctrl", "v"]},
        "save": {"type": "hotkey", "keys": ["ctrl", "s"]},
        "undo": {"type": "hotkey", "keys": ["ctrl", "z"]},
        "select all": {"type": "hotkey", "keys": ["ctrl", "a"]},
        "minimise": {"type": "hotkey", "keys": ["win", "down"]},
        "minimize": {"type": "hotkey", "keys": ["win", "down"]},
        "show desktop": {"type": "hotkey", "keys": ["win", "d"]},
    }
    if text in simple:
        action = dict(simple[text])
        action["risk"] = "low"
        action["reason"] = "local: %s" % text
        return action

    match = re.match(r"(?:type|write)\s+(.+)$", text)
    if match:
        return {"type": "type", "risk": "medium",
                "text": clause.strip()[5:].strip(),
                "reason": "type text"}

    match = re.match(r"(?:search(?: for)?|google)\s+(.+)$", text)
    if match:
        return {"type": "open_url", "risk": "low",
                "url": "https://www.google.com/search?q="
                       + quote_plus(match.group(1)),
                "reason": "web search"}

    return None
