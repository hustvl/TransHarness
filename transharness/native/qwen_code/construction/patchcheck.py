"""Container-side request client; does not execute candidate code."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
import uuid


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--wait", metavar="REQUEST_ID")
    args = parser.parse_args()
    exchange = Path("/work/.check")
    if args.wait:
        request_id = args.wait
        if not (exchange / f"{request_id}.request.json").is_file():
            raise ValueError("unknown request")
    else:
        request_id = uuid.uuid4().hex
        temp = exchange / f"{request_id}.tmp"
        temp.write_text(json.dumps({"id": request_id}))
        temp.rename(exchange / f"{request_id}.request.json")
    result = exchange / f"{request_id}.response.json"
    until = time.monotonic() + 24
    while time.monotonic() < until:
        if result.is_file():
            print(result.read_text())
            return
        time.sleep(0.2)
    print(
        json.dumps(
            {
                "pending": request_id,
                "next": f"/work/tools/patchcheck --wait {request_id}",
            }
        )
    )


if __name__ == "__main__":
    main()
