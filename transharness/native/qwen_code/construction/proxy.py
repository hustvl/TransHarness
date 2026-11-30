"""POST-only streaming model proxy. Credentials stay in the host process.

The relay uses the same protocol without credentials; it is the only member
shared by the isolated session network and Docker's egress bridge.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import argparse
import json
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request


class Proxy:
    def __init__(self, endpoint, key, log, host="0.0.0.0", port=0):
        self.endpoint = endpoint.rstrip("/")
        self.key = key
        self.log = Path(log)
        self.calls = 0
        self.usages = []
        self.transport_errors = []
        self.lock = threading.Lock()
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                self.send_error(405)

            def do_POST(self):
                if self.path != "/v1/chat/completions":
                    self.send_error(404)
                    return
                body = self.rfile.read(int(self.headers["Content-Length"]))
                try:
                    request = json.loads(body)
                except ValueError:
                    self.send_error(400)
                    return
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + service.key,
                }
                started = time.monotonic()
                usage = []
                status = 502
                error = None
                connected = False
                try:
                    req = urllib.request.Request(
                        service.endpoint + "/chat/completions",
                        data=body,
                        headers=headers,
                    )
                    with urllib.request.urlopen(req, timeout=10800) as upstream:
                        connected = True
                        status = upstream.status
                        self.send_response(status)
                        self.send_header(
                            "Content-Type",
                            upstream.headers.get("Content-Type", "application/json"),
                        )
                        self.end_headers()
                        pending = b""
                        while chunk := upstream.read1(65536):
                            self.wfile.write(chunk)
                            self.wfile.flush()
                            pending += chunk
                            while b"\n" in pending:
                                line, pending = pending.split(b"\n", 1)
                                if line.startswith(b"data: "):
                                    try:
                                        value = json.loads(line[6:])
                                    except ValueError:
                                        continue
                                    if value.get("usage"):
                                        usage.append(value["usage"])
                        if pending:
                            try:
                                value = json.loads(pending)
                                if value.get("usage"):
                                    usage.append(value["usage"])
                            except ValueError:
                                pass
                except urllib.error.HTTPError as exc:
                    status = exc.code
                    error = f"upstream HTTP {exc.code}"
                    self.send_response(status)
                    self.end_headers()
                    self.wfile.write(exc.read())
                except Exception as exc:
                    error = type(exc).__name__
                    if not connected:
                        with service.lock:
                            service.transport_errors.append(error)
                    self.send_response(502)
                    self.end_headers()
                finally:
                    with service.lock:
                        service.calls += 1
                        service.usages += usage
                        service.log.parent.mkdir(parents=True, exist_ok=True)
                        with service.log.open("a") as out:
                            out.write(
                                json.dumps(
                                    {
                                        "call": service.calls,
                                        "model": request.get("model"),
                                        "enable_thinking": request.get(
                                            "enable_thinking"
                                        ),
                                        "reasoning_effort": request.get(
                                            "reasoning_effort"
                                        ),
                                        "status": status,
                                        "usage": usage,
                                        "error": error,
                                        "seconds": round(time.monotonic() - started, 3),
                                    }
                                )
                                + "\n"
                            )

        self.server = ThreadingHTTPServer((host, port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def port(self):
        return self.server.server_address[1]

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--endpoint", required=True)
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--log", type=Path, required=True)
    a = p.parse_args()
    with Proxy(a.endpoint, "relay-placeholder", a.log, port=a.port):
        threading.Event().wait()


if __name__ == "__main__":
    main()
