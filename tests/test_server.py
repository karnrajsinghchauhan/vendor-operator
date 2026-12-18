import base64
import json
import threading
import urllib.error
import urllib.request
from dataclasses import replace

import pytest

from vendor_operator.ingest import export_csv
from vendor_operator.models import Listing
from vendor_operator.server import UploadError, make_server, parse_upload
from vendor_operator.simulate import generate

BOUNDARY = "----shelfguardtest"


def _multipart(fields: dict, files: dict) -> bytes:
    out = b""
    for k, v in fields.items():
        out += (f"--{BOUNDARY}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode()
    for name, data in files.items():
        out += (f"--{BOUNDARY}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"{name}\"\r\n"
                "Content-Type: text/csv\r\n\r\n").encode() + data + b"\r\n"
    return out + f"--{BOUNDARY}--\r\n".encode()


def _files(folder):
    return {p.name: p.read_bytes() for p in folder.glob("*.csv")}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


@pytest.fixture
def server(tmp_path):
    srv = make_server("127.0.0.1", 0, tmp_path / "data", token="s3cret")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}", tmp_path
    srv.shutdown()
    srv.server_close()


def _req(base, path, body=None, auth=True, ctype=None):
    req = urllib.request.Request(base + path, data=body, method="POST" if body is not None else "GET")
    if auth:
        req.add_header("Authorization", "Basic " + base64.b64encode(b"brand:s3cret").decode())
    if ctype:
        req.add_header("Content-Type", ctype)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        r = opener.open(req, timeout=30)
        return r.status, r.headers, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode()


CT = f"multipart/form-data; boundary={BOUNDARY}"


def test_requires_token(server):
    base, _ = server
    assert _req(base, "/", auth=False)[0] == 401
    status, _, body = _req(base, "/")
    assert status == 200 and "Rupees found" in body


def test_upload_builds_statement_then_recheck_measures_recovery(server):
    base, tmp = server
    ds, truth = generate(n_cities=4, stores_per_city=6, n_skus=8, hours=72, seed=3)
    export_csv(ds, tmp / "w1")
    status, headers, _ = _req(base, "/analyze", _multipart({"brand": "Acme <b>", "window": "24"},
                                                           _files(tmp / "w1")), ctype=CT)
    assert status == 303
    status, _, page = _req(base, headers["Location"])
    assert status == 200 and "Acme &lt;b&gt;: rupees found" in page and "<b>" not in page

    city_of = {s.store_id: s.city for s in ds.stores}
    fixed = replace(ds, snapshots=tuple(replace(s, units_on_hand=max(s.units_on_hand, 20))
                                        for s in ds.snapshots),
                    listings=tuple(Listing(l.sku_id, l.city, True) for l in ds.listings))
    export_csv(fixed, tmp / "w2")
    status, headers, _ = _req(base, "/recheck", _multipart({"brand": "Acme"}, _files(tmp / "w2")), ctype=CT)
    assert status == 303
    page = _req(base, headers["Location"])[2]
    assert "4 of 4 stockouts resolved" in page

    report = json.loads(_req(base, "/ledger")[2])
    assert report["verified"] and len(report["runs"]) == 2
    assert _req(base, "/")[2].count("/runs/") >= 2
    assert city_of  # silence unused


def test_bad_uploads_are_rejected_cleanly(server):
    base, tmp = server
    status, _, body = _req(base, "/analyze", _multipart({}, {"../../evil.sh": b"x"}), ctype=CT)
    assert status == 400 and "unexpected file" in body
    status, _, body = _req(base, "/analyze", _multipart({}, {"stores.csv": b"store_id,city\n"}), ctype=CT)
    assert status == 400 and "not found" in body
    status, _, body = _req(base, "/analyze", _multipart({"window": "abc"}, {}), ctype=CT)
    assert status == 400 and "whole number" in body
    assert _req(base, "/analyze", b"x", ctype="text/plain")[0] == 400
    assert _req(base, "/recheck", _multipart({}, {"stores.csv": b"a\n"}), ctype=CT)[0] == 400


def test_only_known_run_files_are_served(server):
    base, _ = server
    assert _req(base, "/runs/../ledger.jsonl")[0] == 404
    assert _req(base, "/runs/20260101T000000Z-abcdef/secret.txt")[0] == 404
    assert _req(base, "/nope")[0] == 404
    assert _req(base, "/healthz")[2] == "ok"
    assert _req(base, "/ledger.jsonl")[0] == 200


def test_refuses_public_bind_without_token(tmp_path):
    with pytest.raises(ValueError, match="token"):
        make_server("0.0.0.0", 0, tmp_path, token=None)


def test_parse_upload_strips_paths():
    body = _multipart({"brand": "X"}, {"../../etc/stores.csv": b"store_id,city\n"})
    fields, files = parse_upload(CT, body)
    assert fields == {"brand": "X"} and list(files) == ["stores.csv"]
    with pytest.raises(UploadError):
        parse_upload("text/plain", b"")


def test_unexpected_errors_return_500_without_traceback(server, monkeypatch, capsys):
    from vendor_operator import server as srv_mod
    base, tmp = server
    monkeypatch.setattr(srv_mod, "_analyze", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    ds, _ = generate(n_cities=2, stores_per_city=4, n_skus=5, hours=48, seed=1)
    export_csv(ds, tmp / "w")
    status, _, body = _req(base, "/analyze", _multipart({"brand": "B" * 200}, _files(tmp / "w")), ctype=CT)
    assert status == 500 and "boom" not in body and "internal error" in body
