#!/usr/bin/env python3
"""Check the patch in /work/out with the fixed checker.

The checker runs outside this container: the static gate, the strict
TypeScript build against the pinned DSH, and replay of the compiled patch over
recorded runs.  This command submits /work/out and prints the checker's report.

  patchcheck            submit a new check and wait for its report
  patchcheck --wait N   wait again for the report of check N

A check usually takes a few minutes; give the bash call timeoutMs 600000.
If the call still times out, run `patchcheck --wait N` with the number printed.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

EXCHANGE = Path("/work/.check")
WAIT_SECONDS = 570


def wait(n: int) -> int:
    report = EXCHANGE / f"report-{n}.txt"
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        if report.is_file():
            print(report.read_text(encoding="utf-8"))
            return 0
        time.sleep(2)
    print(f"Check {n} is still running. Run `/work/tools/patchcheck --wait {n}` to get its report.")
    return 3


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--wait", type=int)
    a = ap.parse_args()
    if a.wait is not None:
        if not (EXCHANGE / f"request-{a.wait}.json").is_file():
            print(f"No check {a.wait} was submitted.")
            return 2
        return wait(a.wait)
    n = 1
    while (EXCHANGE / f"request-{n}.json").exists():
        n += 1
    temporary = EXCHANGE / f".request-{n}.tmp"
    temporary.write_text(json.dumps({"n": n, "submitted": time.time()}), encoding="utf-8")
    temporary.rename(EXCHANGE / f"request-{n}.json")
    print(f"Submitted check {n}.", flush=True)
    return wait(n)


if __name__ == "__main__":
    sys.exit(main())
