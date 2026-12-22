"""opendive CLI.

  python opendive.py demo
  python opendive.py doctor
  python opendive.py do "open chrome and then open youtube and play lofi beats"
  python opendive.py observe --seconds 30
  python opendive.py stream        (type partial lines, watch clauses fire)
  python opendive.py bench         (instant stage vs fake model)
  python opendive.py ui            (premium local web UI, preview)
  python opendive.py ui --live     (UI driving real Windows input)

Set a free key first:
  set GEMINI_API_KEY=...        (or OPENROUTER_API_KEY)
  set OPENDIVE_PROVIDER=openrouter
"""

import argparse
import sys
import time

from agent import Agent, Observer, chrome_bookmarks
from capture import FakeSource
from config import Config
from executor import FakeExecutor
from memory import ScreenMemory


def demo():
    memory = ScreenMemory()
    memory.remember_many([
        {"kind": "window", "title": "Google Chrome",
         "detail": "Chrome_WidgetWin_1"},
        {"kind": "tab", "title": "YouTube",
         "detail": "https://www.youtube.com"},
        {"kind": "bookmark", "title": "GitHub",
         "detail": "https://github.com"},
    ])
    agent = Agent(FakeExecutor(), memory=memory)
    print("Simulating speech arriving word by word:\n")
    partials = [
        "open chrome",
        "open chrome and then",
        "open chrome and then open youtube",
        "open chrome and then open youtube and play lofi beats",
    ]
    for partial in partials:
        print('heard: "%s"' % partial)
        agent.feed_partial(partial)
    agent.finish(partials[-1])
    print("\nNote: 'open chrome' and 'open youtube' executed before")
    print("the sentence finished. YouTube resolved to the open tab")
    print("from screen memory, no model call.")
    return 0


def doctor():
    config = Config.from_env()
    print("platform: %s" % sys.platform)
    print("provider: %s, model: %s" % (config.provider, config.model))
    print("api key: %s" % ("set" if config.ready() else
                           "MISSING (local commands still work)"))
    for module, why in [("mss", "screen capture"),
                        ("PIL", "screenshot encoding"),
                        ("pyautogui", "mouse/keyboard"),
                        ("uiautomation", "element table")]:
        try:
            __import__(module)
            print("%s: installed (%s)" % (module, why))
        except ImportError:
            print("%s: not installed (%s)" % (module, why))
    return 0


def build_real_agent(confirm=True):
    from executor import WindowsExecutor
    config = Config.from_env()
    memory = ScreenMemory()
    observer = None
    try:
        from capture import MssSource
        from elements import windows_windows
        observer = Observer(MssSource(), memory=memory,
                            windows_fn=windows_windows,
                            bookmarks_fn=chrome_bookmarks)
        observer.poll_once()
    except Exception as error:
        print("observer unavailable: %s" % error)
    brain = None
    if config.ready():
        from brain import Brain
        brain = Brain(config)
        brain.warm()  # TLS handshake now, not on first request
    confirm_fn = None
    if confirm:
        def confirm_fn(clause, action):
            answer = input("Confirm %r? [y/N] " % clause)
            return answer.strip().lower() == "y"
    elements_fn = None
    try:
        from elements import windows_elements
        elements_fn = windows_elements
    except Exception:
        pass
    return Agent(WindowsExecutor(), memory=memory, brain=brain,
                 observer=observer, confirm_fn=confirm_fn,
                 elements_fn=elements_fn, settle=True)


def main():
    parser = argparse.ArgumentParser(prog="opendive")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo")
    sub.add_parser("doctor")
    p = sub.add_parser("do")
    p.add_argument("text")
    p = sub.add_parser("observe")
    p.add_argument("--seconds", type=int, default=30)
    sub.add_parser("stream")
    p = sub.add_parser("bench")
    p.add_argument("--model-ms", type=int, default=1500)
    p = sub.add_parser("ui")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--live", action="store_true",
                   help="drive real Windows input (default: "
                        "safe preview, simulated execution)")
    p.add_argument("--no-open", action="store_true",
                   help="do not open the browser")
    args = parser.parse_args()

    if args.command == "demo":
        return demo()
    if args.command == "doctor":
        return doctor()
    if args.command == "do":
        agent = build_real_agent()
        agent.run_command(args.text)
        return 0
    if args.command == "observe":
        agent = build_real_agent()
        print("observing for %ds, memory updates on change..."
              % args.seconds)
        end = time.time() + args.seconds
        while time.time() < end:
            if agent.observer and agent.observer.poll_once():
                print("screen changed, memory: %s"
                      % agent.memory.summary())
            time.sleep(1.0)
        print("final memory:\n%s" % agent.memory.describe())
        return 0
    if args.command == "bench":
        import bench
        bench.run(args.model_ms)
        return 0
    if args.command == "ui":
        import ui
        try:
            return ui.serve(port=args.port, live=args.live,
                            open_browser=not args.no_open)
        except RuntimeError as error:
            print(error)
            return 1
    if args.command == "stream":
        agent = build_real_agent()
        print("Type partial transcripts line by line. "
              "Empty line finishes the command.")
        while True:
            line = input("> ")
            if not line.strip():
                agent.finish()
                break
            agent.feed_partial(line)
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
