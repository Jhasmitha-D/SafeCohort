"""Set up and open SafeCohort. start.bat and start.sh run this, so it uses nothing but Python itself.

python start.py               open the page, where a dataset can be loaded
python start.py DATA [...]    clean a zip, folder or CSV files first, then open the page
"""
import json
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
VENV = HERE / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
INSTALLED = VENV / "installed"  # holds the pyproject.toml that was installed


def install():
    """Runs once, and again only when pyproject.toml changes. Everything stays in the .venv folder."""
    wanted = (HERE / "pyproject.toml").read_text(encoding="utf-8")
    if PYTHON.exists() and INSTALLED.exists() and INSTALLED.read_text(encoding="utf-8") == wanted:
        return
    print("First run: installing what SafeCohort needs. This takes about a minute...")
    if subprocess.run([sys.executable, "-m", "venv", str(VENV)]).returncode:
        sys.exit("Python couldn't make a virtual environment. On Ubuntu or Debian, run: sudo apt install python3-venv")
    if subprocess.run([str(PYTHON), "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                       "-e", str(HERE)]).returncode:
        sys.exit("The install failed. Check your internet connection, then start again.")
    INSTALLED.write_text(wanted, encoding="utf-8")


def is_open(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def is_ours(port):
    try:
        with urlopen(f"http://127.0.0.1:{port}/status", timeout=5) as reply:
            return "Patient data" in json.load(reply)["checks"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        return getattr(error, "code", None) == 503  # running, but no dataset is loaded yet


def main(data):
    if sys.version_info < (3, 11):
        sys.exit("SafeCohort needs Python 3.11 or newer. Get it from https://www.python.org/downloads/")
    data = [Path(path).resolve() for path in data]
    for path in data:
        if not path.exists():
            sys.exit(f"There is nothing at {path}. Check the path of your data.")

    port = 8000
    if is_open(port) and is_ours(port):
        if data:
            sys.exit("SafeCohort is already open in another window. Close that window, then start again.")
        print("SafeCohort is already running. Opening it...")
        webbrowser.open(f"http://localhost:{port}")
        return
    while is_open(port):  # another program uses this one
        port += 1

    install()
    if data and subprocess.run([str(PYTHON), "-m", "clinical", *map(str, data)], cwd=HERE).returncode:
        sys.exit(1)
    server = subprocess.Popen([str(PYTHON), "-m", "clinical.query", "--uploads", "--port", str(port)], cwd=HERE)
    try:
        while not is_open(port):
            if server.poll() is not None:
                sys.exit("The server stopped. The reason is above.")
            time.sleep(0.3)
        print(f"\nSafeCohort is open at http://localhost:{port}\n"
              "Keep this window open while you use it. To stop, press Ctrl+C or close this window.\n")
        webbrowser.open(f"http://localhost:{port}")
        server.wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.terminate()
        server.wait()


if __name__ == "__main__":
    main(sys.argv[1:])
