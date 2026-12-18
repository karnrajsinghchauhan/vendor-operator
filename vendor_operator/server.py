"""`shelfguard serve`: a small web app for people who do not use a terminal.

Upload a brand's CSV exports, get the rupees-found statement as a web page.
Upload the next export, get the recovery check. Every run is sealed in one
ledger under the data directory. Standard library only.

Security: binds to 127.0.0.1 by default. To expose it, set a token
(SHELFGUARD_TOKEN or --token); every request then needs HTTP Basic auth with
that token as the password. Uploads are limited in size and to known file
names, and are written only inside the data directory.
"""

from __future__ import annotations

import hmac
import html
import json
import re
import secrets
import sys
import threading
import traceback
from base64 import b64decode
from datetime import datetime, timezone
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .analyze import _analyze
from .htmlreport import CSS, to_html
from .ingest import SCHEMA, IngestError
from .journal import JournalError, verify_report
from .recheck import RecheckError, recheck
from .recheck import render_markdown as render_recheck
from .recovery import DEFAULT_GUARANTEE_INR, render_markdown

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
ALLOWED_FILES = frozenset({f"{n}.csv" for n in SCHEMA} | {"labels.csv", "mapping.json"})
RUN_ID = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$")
RUN_FILES = {"statement.html": "text/html; charset=utf-8", "recheck.html": "text/html; charset=utf-8",
             "statement.md": "text/markdown; charset=utf-8", "result.json": "application/json"}


class UploadError(ValueError):
    pass


def parse_upload(content_type: str, body: bytes) -> tuple[dict[str, str], dict[str, bytes]]:
    """Split a multipart/form-data body into text fields and allowed files."""
    if not content_type.startswith("multipart/form-data"):
        raise UploadError("expected a multipart/form-data upload")
    msg = BytesParser(policy=HTTP).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
    fields: dict[str, str] = {}
    files: dict[str, bytes] = {}
    for part in msg.iter_parts():
        data = part.get_payload(decode=True) or b""
        filename = part.get_filename()
        if filename:
            name = Path(filename.replace("\\", "/")).name
            if name not in ALLOWED_FILES:
                raise UploadError(f"unexpected file {name!r}; allowed: {', '.join(sorted(ALLOWED_FILES))}")
            files[name] = data
        else:
            key = part.get_param("name", header="content-disposition")
            if key:
                fields[str(key)] = data.decode("utf-8", "replace").strip()
    return fields, files


def _page(title: str, body: str, status_note: str = "") -> str:
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{html.escape(title)}</title><style>{CSS}"
            "form{background:#fff;border:1px solid var(--line);padding:16px;margin:12px 0}"
            "label{display:block;margin:8px 0 4px;font-weight:600}input,select{font:inherit;padding:6px}"
            "button{font:inherit;padding:8px 16px;background:var(--accent);color:#fff;border:0;"
            "border-radius:6px;margin-top:12px;cursor:pointer}.err{color:var(--warn)}"
            f"</style></head><body><main>{status_note}{body}</main></body></html>")


class App:
    def __init__(self, data_dir: str | Path, token: str | None = None):
        self.data = Path(data_dir).resolve()
        self.runs = self.data / "runs"
        self.uploads = self.data / "uploads"
        self.ledger = self.data / "ledger.jsonl"
        self.token = token or None
        self.lock = threading.Lock()  # one ledger writer at a time
        self.runs.mkdir(parents=True, exist_ok=True)
        self.uploads.mkdir(parents=True, exist_ok=True)

    def authorised(self, header: str | None) -> bool:
        if not self.token:
            return True
        if not header or not header.startswith("Basic "):
            return False
        try:
            _, _, password = b64decode(header[6:]).decode("utf-8").partition(":")
        except (ValueError, UnicodeDecodeError):
            return False
        return hmac.compare_digest(password.encode(), self.token.encode())

    def new_run(self) -> tuple[str, Path, Path]:
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)
        up, out = self.uploads / run_id, self.runs / run_id
        up.mkdir(parents=True)
        out.mkdir(parents=True)
        return run_id, up, out

    def home(self) -> str:
        recent = sorted((p for p in self.runs.iterdir() if RUN_ID.match(p.name)), reverse=True)[:15]
        rows = "".join(
            f"<tr><td><a href=\"/runs/{p.name}/{f}\">{p.name}</a></td><td>{f.split('.')[0]}</td></tr>"
            for p in recent for f in ("statement.html", "recheck.html") if (p / f).exists())
        files = ", ".join(sorted(ALLOWED_FILES))
        upload = ("<label>Export files</label><input type=\"file\" name=\"files\" multiple "
                  "accept=\".csv,.json\" required>")
        return _page("Q-Comm Shelf Guard", f"""
<h1>Q-Comm Shelf Guard</h1>
<p>Upload a brand's exports to get the rupees-found statement. Upload the next export to measure what was recovered.</p>
<p style="color:var(--muted)">Files: {html.escape(files)}. Required: stores, skus, inventory, purchase_orders, campaigns.</p>
<h2>1. Rupees found</h2>
<form method="post" action="/analyze" enctype="multipart/form-data">
<label>Brand</label><input name="brand" value="Your brand" maxlength="80">
<label>Export granularity</label><select name="periods_per_day"><option value="24">Hourly</option><option value="1">Daily</option></select>
<label>Look-back window (periods)</label><input name="window" type="number" min="1" value="24">
{upload}<br><button>Build statement</button></form>
<h2>2. Recovery check</h2>
<form method="post" action="/recheck" enctype="multipart/form-data">
<label>Brand</label><input name="brand" value="Your brand" maxlength="80">
{upload}<br><button>Check against last statement</button></form>
<h2>Runs</h2><table><thead><tr><th>Run</th><th>Report</th></tr></thead><tbody>{rows or '<tr><td colspan=2>None yet</td></tr>'}</tbody></table>
<p><a href="/ledger">Verify the ledger</a> · <a href="/ledger.jsonl">Download the ledger</a></p>""")

    def analyze(self, fields: dict[str, str], files: dict[str, bytes]) -> str:
        run_id, up, out = self.new_run()
        for name, data in files.items():
            (up / name).write_bytes(data)
        brand = _brand(fields)
        window = _int(fields.get("window"), 24, "window")
        ppd = float(_int(fields.get("periods_per_day"), 24, "periods_per_day"))
        with self.lock:
            result, statement = _analyze(
                up, window, up / "mapping.json" if "mapping.json" in files else None,
                up / "labels.csv" if "labels.csv" in files else None, None, ppd,
                DEFAULT_GUARANTEE_INR, self.ledger)
        md = render_markdown(statement, brand=brand)
        (out / "statement.md").write_text(md, encoding="utf-8")
        (out / "statement.html").write_text(to_html(md, f"{brand}: rupees found"), encoding="utf-8")
        (out / "result.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
        return f"/runs/{run_id}/statement.html"

    def recheck(self, fields: dict[str, str], files: dict[str, bytes]) -> str:
        run_id, up, out = self.new_run()
        for name, data in files.items():
            (up / name).write_bytes(data)
        brand = _brand(fields)
        with self.lock:
            r = recheck(self.ledger, up, mapping_path=up / "mapping.json" if "mapping.json" in files else None)
        md = render_recheck(r, brand)
        (out / "recheck.html").write_text(to_html(md, f"{brand}: recovery check"), encoding="utf-8")
        return f"/runs/{run_id}/recheck.html"


def _brand(fields: dict[str, str]) -> str:
    return (fields.get("brand") or "Your brand")[:80]


def _int(text: str | None, default: int, name: str) -> int:
    if not text:
        return default
    try:
        value = int(text)
    except ValueError as exc:
        raise UploadError(f"{name} must be a whole number") from exc
    if value < 1:
        raise UploadError(f"{name} must be at least 1")
    return value


USER_ERRORS = (UploadError, IngestError, RecheckError, JournalError, ValueError, KeyError)


def make_handler(app: App) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "ShelfGuard"

        def log_message(self, fmt: str, *args) -> None:  # quiet by default
            return

        def _send(self, status: int, body: str | bytes, ctype: str = "text/html; charset=utf-8",
                  headers: dict[str, str] | None = None) -> None:
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _guard(self) -> bool:
            if app.authorised(self.headers.get("Authorization")):
                return True
            self._send(401, "authentication required", "text/plain; charset=utf-8",
                       {"WWW-Authenticate": 'Basic realm="Shelf Guard"'})
            return False

        def do_GET(self) -> None:
            if not self._guard():
                return
            path = self.path.split("?", 1)[0]
            if path == "/":
                return self._send(200, app.home())
            if path == "/healthz":
                return self._send(200, "ok", "text/plain; charset=utf-8")
            if path == "/ledger":
                try:
                    report = verify_report(app.ledger)
                except JournalError as exc:
                    report = {"verified": False, "error": str(exc)}
                return self._send(200, json.dumps(report, indent=2), "application/json")
            if path == "/ledger.jsonl":
                data = app.ledger.read_bytes() if app.ledger.exists() else b""
                return self._send(200, data, "application/x-ndjson")
            parts = path.strip("/").split("/")
            if len(parts) == 3 and parts[0] == "runs" and RUN_ID.match(parts[1]) and parts[2] in RUN_FILES:
                f = app.runs / parts[1] / parts[2]
                if f.is_file():
                    return self._send(200, f.read_bytes(), RUN_FILES[parts[2]])
            self._send(404, _page("Not found", "<h1>Not found</h1><p><a href=\"/\">Home</a></p>"))

        def do_POST(self) -> None:
            if not self._guard():
                return
            path = self.path.split("?", 1)[0]
            if path not in ("/analyze", "/recheck"):
                return self._send(404, "not found", "text/plain; charset=utf-8")
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                length = -1
            if length <= 0 or length > MAX_UPLOAD_BYTES:
                return self._error(413 if length > MAX_UPLOAD_BYTES else 411,
                                   f"upload must have a size and be under {MAX_UPLOAD_BYTES // 2**20} MB")
            try:
                fields, files = parse_upload(self.headers.get("Content-Type", ""), self.rfile.read(length))
                target = (app.analyze if path == "/analyze" else app.recheck)(fields, files)
            except USER_ERRORS as exc:
                return self._error(400, str(exc))
            except Exception:  # never leak a traceback to the browser
                traceback.print_exc(file=sys.stderr)
                return self._error(500, "internal error; the details are in the server log")
            self._send(303, "", headers={"Location": target})

        def _error(self, status: int, message: str) -> None:
            body = (f"<h1>Could not build the report</h1><p class=\"err\">{html.escape(message)}</p>"
                    "<p><a href=\"/\">Back</a></p>")
            self._send(status, _page("Error", body))

    return Handler


def make_server(host: str, port: int, data_dir: str | Path, token: str | None = None) -> ThreadingHTTPServer:
    if host not in ("127.0.0.1", "localhost", "::1") and not token:
        raise ValueError("refusing to listen beyond localhost without a token (set SHELFGUARD_TOKEN)")
    return ThreadingHTTPServer((host, port), make_handler(App(data_dir, token)))
