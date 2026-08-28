import json
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def _read_json(path: Path, default):
    if not path.exists():
        return default
    content = path.read_text().strip()
    if not content:
        return default
    return json.loads(content)


def _read_jsonl_tail(path: Path, limit: int = 20) -> list[dict]:
    if not path.exists():
        return []
    lines = path.read_text().strip().splitlines()
    entries = [json.loads(line) for line in lines if line]
    entries.reverse()
    return entries[:limit]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args):
        pass  # quiet — don't spam stdout on every poll

    def _send_json(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/state":
            tasks = _read_json(DATA / "tasks.json", [])
            events = _read_json(DATA / "calendar.json", [])
            log = _read_jsonl_tail(DATA / "audit_log.jsonl", limit=15)
            self._send_json(
                {
                    "tasks": tasks,
                    "events": events,
                    "log": log,
                    "server_time": datetime.utcnow().isoformat(),
                }
            )
            return

        if self.path == "/" or self.path == "/index.html":
            html_path = Path(__file__).parent / "index.html"
            body = html_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_response(404)
        self.end_headers()


if __name__ == "__main__":
    port = 8420
    print(f"HUD running at http://127.0.0.1:{port}")
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
