"""Element table: the model clicks numbers, not pixels.

Raw coordinate clicking is where free vision models fail most.
Instead the agent lists visible UI elements from Windows UI
Automation, numbers them, and the model answers "click #7".
The bounds come from the OS, so the click lands exactly.

Two speed ideas from Skyfall's candidate ranking
(github.com/PycKamil/skyfall) are adapted here in original
form. First, a large screen is ranked for the request before
the model sees it: shared words first, then words that mean
the same on a control ("sign out" / "log off"), then shared
stems, with text fields getting a small bonus. The model
prompt carries only the top candidates, so it is shorter and
the right element is usually near the top. Second, a click
whose label matches exactly one element never reaches the
model at all; the router resolves it locally.

On Windows this uses the uiautomation package. Any provider
returning element dicts works; tests use a fake tree.
"""

import hashlib
import re

# Words that name the same control. Each group is one concept.
SYNONYMS = [
    {"sign", "log", "login", "logout", "signin", "signout"},
    {"out", "off", "logout", "signout"},
    {"delete", "remove", "trash", "discard", "erase", "bin"},
    {"settings", "preferences", "options", "configuration"},
    {"search", "find", "lookup"},
    {"send", "submit"},
    {"new", "create", "add", "compose"},
    {"close", "dismiss"},
    {"edit", "modify", "change", "rename"},
    {"photo", "picture", "image"},
    {"mail", "email", "message", "messages"},
    {"reload", "refresh"},
    {"buy", "purchase", "checkout", "order"},
    {"cart", "basket", "bag"},
    {"next", "continue", "proceed", "forward"},
    {"previous", "back"},
    {"ok", "accept", "agree", "allow", "confirm"},
    {"cancel", "decline", "reject", "deny"},
    {"profile", "account"},
    {"download", "downloads", "save"},
    {"play", "resume"},
    {"pause", "stop"},
    {"favorite", "favourite", "star", "like", "bookmark"},
    {"help", "support"},
    {"share", "export"},
]

_GROUPS = {}
for _index, _group in enumerate(SYNONYMS):
    for _word in _group:
        _GROUPS.setdefault(_word, set()).add(_index)

STOP_WORDS = {"the", "a", "an", "to", "of", "in", "on", "for",
              "and", "it", "me", "this", "that", "with", "is",
              "at", "please", "click", "press", "tap", "button"}


def words(text):
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]


def label_score(label, task_words):
    """Shared words 10, same-meaning words 6, shared stems 3."""
    score = 0
    for word in set(words(label)):
        if word in STOP_WORDS:
            continue
        if word in task_words:
            score += 10
        elif _GROUPS.get(word) and any(
                not _GROUPS.get(t, set()).isdisjoint(_GROUPS[word])
                for t in task_words):
            score += 6
        elif len(word) >= 4 and any(
                len(t) >= 4 and (t.startswith(word)
                                 or word.startswith(t))
                for t in task_words):
            score += 3
    return score


class ElementTable:
    def __init__(self, elements):
        # elements: [{name, role, bounds:(x,y,w,h)}]
        self.elements = elements

    def describe(self, limit=40, task=None):
        """Compact prompt form, best candidates first.

        Roles are shortened and names truncated; with a task,
        elements are ranked for it and only the top `limit`
        are listed. Numbers always refer to positions in this
        table, so ranking reorders the table itself.
        """
        if task:
            self.rank(task)
        lines = []
        chars = 0
        for i, element in enumerate(self.elements[:limit], 1):
            name = element.get("name", "")[:60]
            line = "#%d %s %r" % (i, element.get("role", ""), name)
            chars += len(line) + 1
            if chars > 1600:
                break
            lines.append(line)
        return "\n".join(lines)

    def rank(self, task):
        """Reorder in place: likely targets first, stable ties."""
        task_words = set(words(task)) - STOP_WORDS
        scored = []
        for index, element in enumerate(self.elements):
            score = label_score(element.get("name", ""), task_words)
            role = element.get("role", "").lower()
            if "edit" in role or "text" in role:
                score += 2
            scored.append((-score, index, element))
        scored.sort(key=lambda s: (s[0], s[1]))
        self.elements = [element for _, _, element in scored]
        return self

    def match_label(self, target):
        """Element number for an exact or unique label, else None.

        Exact normalised label wins. Otherwise the best synonym
        score must be unique and clearly ahead; ambiguity goes
        to the model instead of guessing.
        """
        wanted = " ".join(words(target))
        if not wanted:
            return None
        exact = [i for i, e in enumerate(self.elements, 1)
                 if " ".join(words(e.get("name", ""))) == wanted]
        if not exact:
            # Label head: "Google Event. Starts on 28 December"
            # answers to "google event".
            heads = []
            for i, e in enumerate(self.elements, 1):
                name = e.get("name", "")
                for sep in (". ", ", ", " - ", ": "):
                    if sep in name:
                        head = " ".join(words(name.split(sep)[0]))
                        if head == wanted:
                            heads.append(i)
                        break
            if len(heads) == 1:
                return heads[0]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            return None
        task_words = set(words(target)) - STOP_WORDS
        if not task_words:
            return None
        scored = sorted(
            ((label_score(e.get("name", ""), task_words), i)
             for i, e in enumerate(self.elements, 1)),
            reverse=True)
        if not scored or scored[0][0] < 6:
            return None
        if len(scored) > 1 and scored[1][0] >= scored[0][0]:
            return None
        return scored[0][1]

    def fingerprint(self):
        """Hash of names/roles/bounds, for decision caching."""
        raw = "|".join(
            "%s|%s|%s" % (e.get("role", ""), e.get("name", ""),
                           e.get("bounds", ()))
            for e in self.elements)
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def centre(self, number):
        element = self.elements[number - 1]
        x, y, w, h = element["bounds"]
        return x + w // 2, y + h // 2

    def find(self, name):
        name = name.lower()
        for i, element in enumerate(self.elements, 1):
            if name in element.get("name", "").lower():
                return i
        return None


def windows_elements(max_elements=200):
    """Visible elements of the foreground window via UIA.

    Collects more than the prompt shows; ranking picks the
    candidates. The walk is depth and count capped so a huge
    tree cannot stall the agent.
    """
    import uiautomation as auto
    window = auto.GetForegroundControl()
    elements = []

    def walk(control, depth=0):
        if len(elements) >= max_elements or depth > 6:
            return
        try:
            rect = control.BoundingRectangle
            name = control.Name or ""
            role = control.ControlTypeName or ""
            if name and rect.width() > 0 and rect.height() > 0:
                elements.append({
                    "name": name, "role": role,
                    "bounds": (rect.left, rect.top,
                               rect.width(), rect.height()),
                })
            for child in control.GetChildren():
                walk(child, depth + 1)
        except Exception:
            return

    walk(window)
    return ElementTable(elements)


def windows_windows():
    """Open top-level windows, for screen memory."""
    import uiautomation as auto
    windows = []
    for control in auto.GetRootControl().GetChildren():
        try:
            if control.Name and control.ClassName:
                windows.append({"kind": "window",
                                "title": control.Name,
                                "detail": control.ClassName})
        except Exception:
            continue
    return windows
