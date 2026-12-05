"""Keep command output and solver logs in UTF-8 on every platform."""

import sys


def configure_utf8():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
