"""Element table: the model clicks numbers, not pixels.

Raw coordinate clicking is where free vision models fail most.
Instead the agent lists visible UI elements from Windows UI
Automation, numbers them, and the model answers "click #7".
The bounds come from the OS, so the click lands exactly.

On Windows this uses the uiautomation package. Any provider
returning element dicts works; tests use a fake tree.
"""


class ElementTable:
    def __init__(self, elements):
        # elements: [{name, role, bounds:(x,y,w,h)}]
        self.elements = elements

    def describe(self, limit=60):
        lines = []
        for i, element in enumerate(self.elements[:limit], 1):
            lines.append("#%d %s %r" % (i, element.get("role", ""),
                                        element.get("name", "")))
        return "\n".join(lines)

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


def windows_elements(max_elements=80):
    """Visible elements of the foreground window via UIA."""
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
