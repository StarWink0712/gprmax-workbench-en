"""Check the installed launcher serves the UI, using isolated local data."""

import os
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


def main():
    project = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="gpr-startup-") as directory:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        launcher = (
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "scripts/start.ps1"]
            if os.name == "nt" else ["bash", "scripts/start.sh"]
        )
        with (Path(directory) / "ui.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                [*launcher, "--port", str(port), "--data-dir", str(Path(directory) / "data")],
                cwd=project, stdout=log, stderr=subprocess.STDOUT,
            )
            try:
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError("UI exited before serving HTTP")
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}", timeout=2) as response:
                            html = response.read().decode("utf-8")
                            if response.status == 200 and "nicegui" in html.lower():
                                print("Installed launcher: HTTP 200, NiceGUI page received")
                                break
                    except (urllib.error.URLError, TimeoutError):
                        pass
                    time.sleep(.25)
                else:
                    raise RuntimeError("UI startup timed out")
            except Exception:
                log.flush()
                print((Path(directory) / "ui.log").read_text("utf-8"))
                raise
            finally:
                # Only this verification launcher and its descendants are stopped.
                import psutil
                try:
                    parent = psutil.Process(process.pid)
                    children = parent.children(recursive=True)
                    for child in reversed(children):
                        child.terminate()
                    parent.terminate()
                    _, alive = psutil.wait_procs([*children, parent], timeout=10)
                    for child in alive:
                        child.kill()
                except psutil.NoSuchProcess:
                    pass
                process.wait(timeout=10)


if __name__ == "__main__":
    main()
