"""Local fast-path router: known intents never touch the model.

The model round trip is the slow part of every screen agent,
one to seven seconds depending on provider. "Open Chrome" does
not need a vision model. This router recognises the common
intents deterministically and turns them into actions in
microseconds. Only genuinely visual or ambiguous clauses fall
through to the model.

The shape follows the decision cascade in Skyfall
(github.com/PycKamil/skyfall), whose instant grammar plus
per-app keymap answers everyday requests in about a
millisecond while its model stage takes over a second:
normalise the phrasing first (polite openings, filler,
punctuation), match a fixed grammar of commands, map each
command through a per-app keymap, and decline plainly when
the front app has nothing to do that with instead of paying
for a model call that can only guess. The implementation
here is original and Windows-shaped.

Screen memory is consulted first: "open YouTube" switches to
the already-open tab when memory knows one, else opens the
bookmark, else opens the site. A click whose label matches
exactly one visible element also resolves here, with no
model call.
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

# Spoken aliases: what people say versus what the thing is called.
ALIASES = {
    "email": "gmail", "mail": "gmail", "browser": "chrome",
    "files": "file explorer", "calc": "calculator",
    "code": "vs code", "yt": "youtube", "insta": "instagram",
}

# Per-app keymap. "*" applies everywhere. A command missing from
# the front app's entry declines instead of guessing, but only
# when we actually know the front app and it is in the table.
# Apps not in the table get the "*" keys plus browser defaults,
# because on Windows those shortcuts are near universal.
BROWSERS = ("chrome", "edge", "firefox", "brave", "opera")
EDITORS = ("notepad", "word", "excel", "powerpoint", "vs code",
           "code", "paint")
KEYMAP = {
    "*": {
        "undo": ["ctrl", "z"], "redo": ["ctrl", "y"],
        "copy": ["ctrl", "c"], "paste": ["ctrl", "v"],
        "cut": ["ctrl", "x"], "select_all": ["ctrl", "a"],
        "save": ["ctrl", "s"], "print": ["ctrl", "p"],
        "find": ["ctrl", "f"], "zoom_in": ["ctrl", "="],
        "zoom_out": ["ctrl", "-"], "actual_size": ["ctrl", "0"],
    },
    "browser": {
        "new_tab": ["ctrl", "t"], "close_tab": ["ctrl", "w"],
        "next_tab": ["ctrl", "tab"],
        "prev_tab": ["ctrl", "shift", "tab"],
        "reopen_tab": ["ctrl", "shift", "t"],
        "reload": ["f5"], "back": ["alt", "left"],
        "forward": ["alt", "right"], "address_bar": ["ctrl", "l"],
        "bookmark": ["ctrl", "d"], "history": ["ctrl", "h"],
        "downloads": ["ctrl", "j"],
        "private_window": ["ctrl", "shift", "n"],
    },
    "editor": {
        "new_tab": ["ctrl", "n"],
    },
}

# Grammar phrase -> keymap command name.
PHRASES = {
    "new tab": "new_tab", "close tab": "close_tab",
    "next tab": "next_tab", "previous tab": "prev_tab",
    "prev tab": "prev_tab", "reopen tab": "reopen_tab",
    "reopen closed tab": "reopen_tab",
    "refresh": "reload", "reload": "reload",
    "go back": "back", "back": "back",
    "go forward": "forward", "forward": "forward",
    "address bar": "address_bar", "url bar": "address_bar",
    "bookmark this": "bookmark", "bookmark page": "bookmark",
    "history": "history", "downloads": "downloads",
    "private window": "private_window",
    "incognito window": "private_window",
    "zoom in": "zoom_in", "zoom out": "zoom_out",
    "actual size": "actual_size", "reset zoom": "actual_size",
    "undo": "undo", "redo": "redo", "copy": "copy",
    "paste": "paste", "cut": "cut", "select all": "select_all",
    "save": "save", "print": "print",
}

SIMPLE = {
    "pause": {"type": "press", "key": "space"},
    "play": {"type": "press", "key": "space"},
    "fullscreen": {"type": "press", "key": "f"},
    "full screen": {"type": "press", "key": "f"},
    "mute": {"type": "press", "key": "m"},
    "minimise": {"type": "hotkey", "keys": ["win", "down"]},
    "minimize": {"type": "hotkey", "keys": ["win", "down"]},
    "maximise": {"type": "hotkey", "keys": ["win", "up"]},
    "maximize": {"type": "hotkey", "keys": ["win", "up"]},
    "show desktop": {"type": "hotkey", "keys": ["win", "d"]},
    "task view": {"type": "hotkey", "keys": ["win", "tab"]},
    "screenshot": {"type": "hotkey", "keys": ["win", "shift", "s"]},
    "lock screen": {"type": "hotkey", "keys": ["win", "l"]},
    "close window": {"type": "hotkey", "keys": ["alt", "f4"],
                     "risk": "high"},
}

SESSION_CONTROL = {"stop", "stop it", "stop that", "cancel",
                   "cancel that", "wait", "never mind",
                   "nevermind", "forget it"}
REPEAT = {"more", "again", "keep going", "one more",
          "even more", "a bit more", "a little more"}

KEY_NAMES = {
    "enter": "enter", "return": "enter", "escape": "esc",
    "esc": "esc", "tab": "tab", "space": "space",
    "spacebar": "space", "backspace": "backspace",
    "delete key": "delete", "home": "home", "end": "end",
    "page up": "pageup", "page down": "pagedown",
    "up arrow": "up", "down arrow": "down",
    "left arrow": "left", "right arrow": "right",
    "up": "up", "down": "down", "left": "left", "right": "right",
}

POLITE = ("please ", "can you ", "could you ", "would you ",
          "hey ", "okay ", "ok ", "um ", "uh ", "so ",
          "just ", "now ")


def normalise(clause):
    """Fold phrasing so the grammar sees one shape.

    Lowercase, drop polite openings and trailing please, strip
    sentence punctuation. The payload of type/write is taken
    from the original clause, never from this.
    """
    text = clause.strip().lower().strip(" .!?")
    changed = True
    while changed:
        changed = False
        for prefix in POLITE:
            if text.startswith(prefix):
                text = text[len(prefix):].strip()
                changed = True
    if text.endswith(" please"):
        text = text[:-len(" please")].strip()
    return text.strip(" .!?")


def _edit_distance(a, b):
    if abs(len(a) - len(b)) > 2:
        return 3
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _heard(name, table):
    """Unique near-miss in a name table, for speech errors.

    Only for opening things, which does little harm when wrong,
    and only when one candidate is strictly closest.
    """
    joined = re.sub(r"[^a-z0-9]", "", name)
    if len(joined) < 5:
        return None
    allowed = 2 if len(joined) >= 8 else 1
    near = []
    for key in table:
        other = re.sub(r"[^a-z0-9]", "", key)
        if len(other) < 5:
            continue
        distance = _edit_distance(joined, other)
        if distance <= allowed:
            near.append((distance, key))
    if not near:
        return None
    near.sort()
    if len(near) > 1 and near[0][0] == near[1][0]:
        return None
    return near[0][1]


def _app_kind(front_app):
    if not front_app:
        return None
    name = front_app.lower()
    if any(browser in name for browser in BROWSERS):
        return "browser"
    if any(editor in name for editor in EDITORS):
        return "editor"
    return "other"


def _keymap_action(command, front_app):
    kind = _app_kind(front_app)
    if command in KEYMAP["*"]:
        keys = KEYMAP["*"][command]
    elif kind in KEYMAP and command in KEYMAP[kind]:
        keys = KEYMAP[kind][command]
    elif kind == "editor":
        return {"type": "decline", "risk": "low",
                "reason": "%s has nothing to %s"
                          % (front_app, command.replace("_", " "))}
    else:
        keys = KEYMAP["browser"].get(command)
        if keys is None:
            return None
    return {"type": "hotkey", "keys": list(keys), "risk": "low",
            "reason": "keymap: %s" % command}


def route(clause, memory=None, front_app=None, last_scroll=None,
          elements=None):
    """Return an action dict, or None to fall through to model."""
    text = normalise(clause)

    if text in SESSION_CONTROL:
        return {"type": "stop", "risk": "low",
                "reason": "session control: %s" % text}
    if text in REPEAT and last_scroll:
        return {"type": "scroll", "risk": "low",
                "amount": last_scroll,
                "reason": "repeat last scroll"}

    # Scroll with amount words: a bit / a lot / by N.
    match = re.match(
        r"(?:keep )?scroll(?:ing)?(?: (down|up))?"
        r"(?: (a bit|a little|a lot|far|by \d+))?$", text)
    if match:
        direction = match.group(1) or "down"
        amount_word = match.group(2) or ""
        steps = 1
        if amount_word in ("a lot", "far"):
            steps = 5
        elif amount_word.startswith("by "):
            steps = max(1, min(20, int(amount_word[3:])))
        amount = -600 * steps if direction == "down" else 600 * steps
        return {"type": "scroll", "risk": "low", "amount": amount,
                "reason": "scroll %s x%d" % (direction, steps)}

    # Press a named key, digit, or combo: "press 7", "press ctrl t".
    match = re.match(r"(?:press|hit|tap) (.+)$", text)
    if match:
        what = match.group(1).strip()
        if what in KEY_NAMES:
            return {"type": "press", "key": KEY_NAMES[what],
                    "risk": "low", "reason": "press %s" % what}
        if re.fullmatch(r"[a-z0-9]", what):
            return {"type": "press", "key": what, "risk": "low",
                    "reason": "press %s" % what}
        parts = [p for p in re.split(r"[ +]+", what) if p]
        mods = {"ctrl": "ctrl", "control": "ctrl", "alt": "alt",
                "shift": "shift", "win": "win", "windows": "win"}
        if (len(parts) >= 2 and all(p in mods for p in parts[:-1])
                and re.fullmatch(r"[a-z0-9]|f\d{1,2}", parts[-1])):
            keys = [mods[p] for p in parts[:-1]] + [parts[-1]]
            return {"type": "hotkey", "keys": keys, "risk": "low",
                    "reason": "press %s" % "+".join(keys)}
        # Not a key we know: maybe an element label, fall through.

    # Tab by number.
    match = re.match(r"(?:go to |switch to )?tab (\d)$", text)
    if match:
        return {"type": "hotkey", "risk": "low",
                "keys": ["ctrl", match.group(1)],
                "reason": "tab %s" % match.group(1)}
    if text in ("last tab", "go to last tab"):
        return {"type": "hotkey", "keys": ["ctrl", "9"],
                "risk": "low", "reason": "last tab"}

    # Find on page: open find, type the text, confirm.
    match = re.match(r"find (.+)$", text)
    if match and "youtube" not in text:
        target = clause.strip()[len("find "):].strip(" .!?")
        return {"type": "sequence", "risk": "low",
                "reason": "find on page: %s" % target,
                "actions": [
                    {"type": "hotkey", "keys": ["ctrl", "f"]},
                    {"type": "type", "text": target},
                    {"type": "press", "key": "enter"},
                ]}

    # Search a named site directly by URL template, instead of
    # opening the site and hunting for its search box.
    match = re.match(r"(?:search|look up|find) (.+?) on "
                     r"(github|youtube|wikipedia|amazon|reddit|"
                     r"stack overflow|google)$", text)
    if match:
        templates = {
            "github": "https://github.com/search?q=",
            "youtube": "https://www.youtube.com/results?search_query=",
            "wikipedia": "https://en.wikipedia.org/w/index.php?search=",
            "amazon": "https://www.amazon.in/s?k=",
            "reddit": "https://www.reddit.com/search/?q=",
            "stack overflow": "https://stackoverflow.com/search?q=",
            "google": "https://www.google.com/search?q=",
        }
        return {"type": "open_url", "risk": "low",
                "url": templates[match.group(2)]
                       + quote_plus(match.group(1)),
                "reason": "%s search" % match.group(2)}

    # Creation: "write a new email" clicks the unique New
    # Message style control when one is on screen.
    match = re.match(
        r"(?:compose|create|write|start|make|draft|begin|add) "
        r"(?:a |an )?(?:new )?"
        r"(email|mail|message|event|meeting|document|file|note)$",
        text)
    if match and elements is not None:
        nouns = {"email": ("new message", "compose", "new mail"),
                 "mail": ("new message", "compose"),
                 "message": ("new message", "compose"),
                 "event": ("new event", "create event"),
                 "meeting": ("new meeting", "new event"),
                 "document": ("new document", "new file"),
                 "file": ("new file", "new document"),
                 "note": ("new note", "create note")}
        for label in nouns[match.group(1)]:
            hit = elements.match_label(label)
            if hit is not None:
                x, y = elements.centre(hit)
                return {"type": "click", "x": x, "y": y,
                        "element": hit, "risk": "medium",
                        "reason": "creation control: %s"
                                  % elements.elements[hit - 1]["name"]}

    # Media: play/search on YouTube
    match = re.match(r"(?:play|search(?: for)?|find)\s+(.+?)(?:\s+on youtube)?$", text)
    if match and ("youtube" in text or text.startswith("play")):
        query = match.group(1).replace(" on youtube", "").strip()
        return {"type": "open_url", "risk": "low",
                "url": "https://www.youtube.com/results?search_query="
                       + quote_plus(query),
                "reason": "youtube search: %s" % query}

    # Switch state: "turn off bluetooth" clicks only when the
    # switch is not already off. State comes from the element
    # table when the provider reports it.
    match = re.match(r"(?:turn|switch) (on|off) (.+)$", text)
    if match and elements is not None:
        hit = elements.match_label(match.group(2))
        if hit is not None:
            element = elements.elements[hit - 1]
            want_on = match.group(1) == "on"
            if "on" in element and bool(element["on"]) == want_on:
                return {"type": "decline", "risk": "low",
                        "reason": "%s is already %s"
                                  % (element["name"],
                                     match.group(1))}
            x, y = elements.centre(hit)
            return {"type": "click", "x": x, "y": y,
                    "element": hit, "risk": "medium",
                    "reason": "switch %s %s"
                              % (match.group(1), element["name"])}

    # Click a labelled element, resolved locally when unique.
    match = re.match(r"(?:click|tap|press) (?:the )?(.+)$", text)
    if match and elements is not None:
        hit = elements.match_label(match.group(1))
        if hit is not None:
            x, y = elements.centre(hit)
            return {"type": "click", "x": x, "y": y,
                    "element": hit, "risk": "medium",
                    "reason": "local label match: %s"
                              % elements.elements[hit - 1]["name"]}

    # Quit / close a named app: focus it, then close. High risk,
    # so the safety gate asks first; unsaved work is at stake.
    match = re.match(r"(?:quit|close) (.+)$", text)
    if match and match.group(1) not in ("tab", "window", "this",
                                        "it"):
        target = match.group(1).strip()
        if memory is not None:
            hits = memory.search(target, kinds=("window", "tab"))
            if hits:
                return {"type": "sequence", "risk": "high",
                        "reason": "quit %s" % hits[0].title,
                        "actions": [
                            {"type": "focus",
                             "title": hits[0].title},
                            {"type": "hotkey",
                             "keys": ["alt", "f4"]},
                        ]}
        return None

    # Open X
    match = re.match(r"(?:open|launch|start|go to|switch to)\s+(.+)$", text)
    if match:
        target = match.group(1).strip()
        for prefix in ("the ", "my ", "a ", "an "):
            if target.startswith(prefix):
                target = target[len(prefix):]
        target = ALIASES.get(target, target)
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
        heard = _heard(target, {**SITES, **APPS})
        if heard in SITES:
            return {"type": "open_url", "risk": "low",
                    "url": SITES[heard],
                    "reason": "heard as %s" % heard}
        if heard in APPS:
            return {"type": "open_app", "risk": "low",
                    "app": APPS[heard],
                    "reason": "heard as %s" % heard}
        return None  # unknown target: let the model look

    if text in PHRASES:
        return _keymap_action(PHRASES[text], front_app)
    if text in SIMPLE:
        action = dict(SIMPLE[text])
        action.setdefault("risk", "low")
        action["reason"] = "local: %s" % text
        return action

    match = re.match(r"(type|write)\s+(.+)$", clause.strip(),
                     re.IGNORECASE)
    if match:
        payload = match.group(2).strip()
        if len(payload) >= 2 and payload[0] == payload[-1] \
                and payload[0] in "\"'":
            payload = payload[1:-1]
        return {"type": "type", "risk": "medium",
                "text": payload, "reason": "type text"}

    match = re.match(r"(?:search(?: for)?|google)\s+(.+)$", text)
    if match:
        return {"type": "open_url", "risk": "low",
                "url": "https://www.google.com/search?q="
                       + quote_plus(match.group(1)),
                "reason": "web search"}

    return None
