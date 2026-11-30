"""Scripted, local OpenAI Chat Completions service; never forwards requests.

Each script entry is an assistant message (content/reasoning_content/tool_calls).
Exhausting the script is a protocol error, not an implicit final answer.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from typing import Any


class FakeModel:
    def __init__(
        self, replies: list[dict[str, Any]], log: Path, host="127.0.0.1", port=0
    ):
        self.replies = deepcopy(replies)
        self.log = Path(log)
        self.requests: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        service = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def do_POST(self):
                if self.path not in ("/chat/completions", "/v1/chat/completions"):
                    self.send_error(404)
                    return
                try:
                    request = json.loads(
                        self.rfile.read(int(self.headers["Content-Length"]))
                    )
                except (ValueError, KeyError):
                    self.send_error(400)
                    return
                with service.lock:
                    index = len(service.requests)
                    service.requests.append(request)
                    service.log.parent.mkdir(parents=True, exist_ok=True)
                    with service.log.open("a") as out:
                        out.write(
                            json.dumps(
                                {"index": index, "path": self.path, "body": request}
                            )
                            + "\n"
                        )
                    reply = (
                        deepcopy(service.replies[index])
                        if index < len(service.replies)
                        else None
                    )
                if reply is None:
                    self.send_error(409, "Fake model script exhausted")
                    return
                calls = reply.get("tool_calls", [])
                finish = reply.pop("_finish_reason", "tool_calls" if calls else "stop")
                common = {
                    "id": f"fake-{index}",
                    "object": "chat.completion",
                    "created": 0,
                    "model": request.get("model", "fake"),
                }
                usage = {
                    "prompt_tokens": 32,
                    "completion_tokens": 8,
                    "total_tokens": 40,
                }
                if request.get("stream"):
                    delta = {"role": "assistant", **reply}
                    if calls:
                        delta["tool_calls"] = [
                            {"index": i, **call} for i, call in enumerate(calls)
                        ]
                    chunks = [
                        {
                            **common,
                            "object": "chat.completion.chunk",
                            "choices": [
                                {"index": 0, "delta": delta, "finish_reason": None}
                            ],
                        },
                        {
                            **common,
                            "object": "chat.completion.chunk",
                            "usage": usage,
                            "choices": [
                                {"index": 0, "delta": {}, "finish_reason": finish}
                            ],
                        },
                    ]
                    body = (
                        "".join("data: " + json.dumps(c) + "\n\n" for c in chunks)
                        + "data: [DONE]\n\n"
                    ).encode()
                    content_type = "text/event-stream"
                else:
                    body = json.dumps(
                        {
                            **common,
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {"role": "assistant", **reply},
                                    "finish_reason": finish,
                                }
                            ],
                            "usage": usage,
                        }
                    ).encode()
                    content_type = "application/json"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer((host, port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address
        return f"http://{host}:{port}/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def tool_call(call_id: str, name: str, args: dict) -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("script", type=Path)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    with FakeModel(
        json.loads(args.script.read_text()), args.log, args.host, args.port
    ) as service:
        print(service.base_url, flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
