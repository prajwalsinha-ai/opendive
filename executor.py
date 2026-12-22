"""Executor: turn actions into real input on Windows.

pyautogui drives mouse and keyboard; app and URL launching go
through the OS. Every action is checked against the kill
switch first: if the user has pressed Esc or moved the mouse
to a corner, nothing executes.

FakeExecutor records actions instead, which is how the whole
pipeline is tested without a Windows machine.
"""

import os
import subprocess
import sys
import webbrowser


class KillSwitch:
    def __init__(self):
        self.tripped = False

    def trip(self):
        self.tripped = True

    def check(self):
        if self.tripped:
            raise RuntimeError("kill switch tripped")


class FakeExecutor:
    def __init__(self):
        self.done = []
        self.kill = KillSwitch()

    def execute(self, action):
        self.kill.check()
        if action.get("type") == "sequence":
            outcomes = [self.execute(step)
                        for step in action["actions"]]
            return "sequence: " + ", ".join(outcomes)
        self.done.append(action)
        return "fake: %s" % action.get("type")


class WindowsExecutor:
    def __init__(self):
        if sys.platform != "win32":
            raise RuntimeError("WindowsExecutor needs Windows; "
                               "use FakeExecutor elsewhere")
        import pyautogui
        pyautogui.FAILSAFE = True   # mouse to corner aborts
        pyautogui.PAUSE = 0.05
        self.gui = pyautogui
        self.kill = KillSwitch()

    def execute(self, action):
        self.kill.check()
        kind = action["type"]
        if kind == "sequence":
            outcomes = [self.execute(step)
                        for step in action["actions"]]
            return "sequence: " + ", ".join(outcomes)
        if kind == "open_app":
            app = action["app"]
            if app.endswith(":"):
                os.startfile(app)
            else:
                subprocess.Popen(["cmd", "/c", "start", "", app],
                                 shell=False)
            return "opened %s" % app
        if kind == "open_url":
            webbrowser.open(action["url"])
            return "opened %s" % action["url"]
        if kind == "focus":
            return self._focus(action["title"])
        if kind == "click":
            self.gui.click(action["x"], action["y"])
            return "clicked %d,%d" % (action["x"], action["y"])
        if kind == "type":
            self.gui.typewrite(action["text"], interval=0.01)
            return "typed %d chars" % len(action["text"])
        if kind == "press":
            self.gui.press(action["key"])
            return "pressed %s" % action["key"]
        if kind == "hotkey":
            self.gui.hotkey(*action["keys"])
            return "hotkey %s" % "+".join(action["keys"])
        if kind == "scroll":
            self.gui.scroll(action["amount"])
            return "scrolled %d" % action["amount"]
        raise ValueError("unknown action %r" % kind)

    def _focus(self, title):
        import uiautomation as auto
        for control in auto.GetRootControl().GetChildren():
            try:
                if title.lower() in (control.Name or "").lower():
                    control.SetFocus()
                    return "focused %s" % control.Name
            except Exception:
                continue
        return "window not found: %s" % title
