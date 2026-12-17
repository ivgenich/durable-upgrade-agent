"""A CI-only lint ddra does not run: no print( call in ext/. Exit 1 and name the file when one is found."""

import pathlib
import sys

found = [str(p) for p in sorted(pathlib.Path("ext").rglob("*.py")) if "print(" in p.read_text(encoding="utf-8")]
for path in found:
    print(f"{path}: print( is not allowed in ext/")
sys.exit(1 if found else 0)
