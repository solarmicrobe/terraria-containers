#!/usr/bin/env python3
"""Prevent publishing a chart whose default images do not exist yet."""
import re
import subprocess
import sys
from pathlib import Path


def images(rendered):
    return sorted(set(re.findall(r'''^\s*(?:-\s*)?image:\s*["']?([^\s"']+)''', rendered, flags=re.MULTILINE)))


if __name__ == "__main__":
    references = images(Path(sys.argv[1]).read_text())
    if not references:
        raise SystemExit("No default chart images found")
    for reference in references:
        subprocess.run(["docker", "manifest", "inspect", reference], check=True, stdout=subprocess.DEVNULL)
