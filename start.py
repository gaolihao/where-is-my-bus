"""Double-click this to start Where Is My Bus and open it in Chrome.

While its window is open, it also writes down how accurate the live times are. Close the window to
stop. It needs the steps under "Try it" in README.md to have been done once.
"""

import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGE = "http://localhost:8300"


def ready() -> bool:
    try:
        with urllib.request.urlopen(PAGE + "/healthz", timeout=2) as reply:
            return reply.status == 200
    except (urllib.error.URLError, OSError):
        return False


def show() -> None:
    for folder in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        chrome = Path(os.environ.get(folder, "")) / "Google/Chrome/Application/chrome.exe"
        if os.environ.get(folder) and chrome.exists():
            subprocess.Popen([str(chrome), PAGE])
            return
    webbrowser.open(PAGE)


def main() -> int:
    if ready():
        print("It's already running.")
        show()
        return 0
    python = next((p for p in HERE.glob(".venv/*/python*") if p.stem == "python"), None)
    if not python or not (HERE / "data" / "schedule.db").exists():
        print('Not set up yet. Follow the steps under "Try it" in README.md first.')
        return 1
    print("Starting. This takes about 10 seconds.")
    server = subprocess.Popen([str(python), "-m", "bus.app"], cwd=HERE)
    while server.poll() is None and not ready():
        time.sleep(0.5)
    if server.poll() is None:
        show()
        print(f"\nWhere Is My Bus is at {PAGE}\nClose this window to stop it.\n")
    try:
        return server.wait()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    code = main()
    if code:
        input("Something went wrong. Press Enter to close.")
    sys.exit(code)
