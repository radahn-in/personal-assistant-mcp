import json
import re
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
VAULT = DATA / "vault"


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
                    "server_time": datetime.now(UTC).isoformat(),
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

        if self.path == "/api/graph":
            graph = _build_graph()
            self._send_json(graph)
            return

        self.send_response(404)
        self.end_headers()


def _parse_note_for_graph(path: Path) -> dict | None:
    text = path.read_text()
    parts = text.split("---", 2)
    if len(parts) < 3:
        return None
    fm_text, body = parts[1], parts[2]

    fields = {}
    for line in fm_text.strip().splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()

    links = re.findall(r"\[\[([^\]]+)\]\]", body)

    return {
        "id": fields.get("id", path.stem),
        "type": fields.get("type", "note"),
        "title": fields.get("title", path.stem),
        "status": fields.get("status") or None,
        "links": links,
    }


def _build_graph(include_archived: bool = False) -> dict:
    nodes = []
    title_to_id = {}

    if VAULT.exists():
        for path in VAULT.glob("*.md"):
            note = _parse_note_for_graph(path)
            if note:
                nodes.append(note)
                title_to_id[note["title"]] = note["id"]

    if include_archived and (VAULT / "archive").exists():
        for path in (VAULT / "archive").glob("*.md"):
            note = _parse_note_for_graph(path)
            if note:
                note["archived"] = True
                nodes.append(note)
                title_to_id[note["title"]] = note["id"]

    edges = []
    for note in nodes:
        for link_title in note["links"]:
            target_id = title_to_id.get(link_title)
            edges.append(
                {
                    "source": note["id"],
                    "target": target_id,  # None if dangling
                    "target_title": link_title,
                    "dangling": target_id is None,
                }
            )

    return {"nodes": nodes, "edges": edges}


if __name__ == "__main__":
    port = 8420
    print(f"HUD running at http://127.0.0.1:{port}")
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
