import json
from pathlib import Path

import pytest

from vendor_operator.storefront import (ACTORS, ApifyClient, ScanConfig, actor_input,
                                        estimate_cost_usd, normalize, scan, short_location,
                                        zepto_product_pass)

FIX = Path(__file__).parent / "fixtures"


def rows(platform):
    return json.loads((FIX / f"{platform}_rows.json").read_text())


CFG = ScanConfig(brand="Farmley", queries=("makhana",),
                 locations=("Saket, New Delhi", "Rohini, New Delhi"), max_items_per_platform=200)


def test_blinkit_rows_normalise_and_filter_to_the_brand():
    obs = normalize("blinkit", rows("blinkit"), brand="Farmley")
    assert len(obs) == 4  # other brand dropped
    first = obs[0]
    assert (first.platform, first.store_id, first.product_id) == ("blinkit", "30377", "111")
    assert first.in_stock and first.price == 99 and first.pack == "60 g" and first.units_left == 6
    assert not obs[1].in_stock


def test_zepto_and_instamart_rows_normalise():
    z = normalize("zepto", rows("zepto"), brand="farmley")
    assert [o.in_stock for o in z] == [True, False]
    assert z[0].price == 95  # discounted price is what the shopper pays
    i = normalize("instamart", rows("instamart"), brand="Farmley")
    assert i[0].store_id == "1135720" and i[0].sponsored and i[0].search_rank == 3
    assert i[0].product_id == "VAR1"


def test_unknown_platform_is_rejected():
    with pytest.raises(ValueError):
        normalize("bigbasket", [], brand="x")


def test_actor_inputs_use_brand_filters_and_caps():
    b = actor_input("blinkit", CFG)
    assert b["searchQueries"] == ["Farmley makhana"] and b["locations"] == list(CFG.locations)
    assert b["productsLimit"] * len(CFG.locations) <= 200
    z = actor_input("zepto", CFG)
    assert z["brands"] == ["Farmley"] and z["maxItems"] == 200
    i = actor_input("instamart", CFG)
    assert i["searchQueries"] == ["Farmley makhana"] and i["maxItems"] == 200
    assert z["searchQueries"] == ["makhana"]  # Zepto filters by brand upstream


def test_brand_is_not_added_twice_to_a_query():
    cfg = ScanConfig(brand="Farmley", queries=("farmley makhana",), locations=("x",))
    assert actor_input("blinkit", cfg)["searchQueries"] == ["farmley makhana"]


def test_config_validation():
    with pytest.raises(ValueError):
        ScanConfig(brand="", queries=("x",), locations=("y",))
    with pytest.raises(ValueError):
        ScanConfig(brand="b", queries=(), locations=("y",))
    with pytest.raises(ValueError):
        ScanConfig(brand="b", queries=("x",), locations=("y",), platforms=("flipkart",))
    with pytest.raises(ValueError):
        ScanConfig(brand="b", queries=("x",), locations=("y",), max_items_per_platform=0)


def test_cost_estimate_is_the_worst_case_cap():
    cost = estimate_cost_usd(CFG)
    base = sum(200 * a.usd_per_row + a.usd_per_start for a in ACTORS.values())
    second_pass = 200 * ACTORS["zepto"].usd_per_row + ACTORS["zepto"].usd_per_start
    assert cost == pytest.approx(base + second_pass)


def test_client_needs_a_token(monkeypatch):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="APIFY_TOKEN"):
        ApifyClient.from_env()


def fake_http(fail=None, statuses=("SUCCEEDED",), log=None):
    """Simulates Apify: start run -> poll status -> read dataset."""
    polls = iter(statuses * 10)

    def http(method, url, payload, token):
        if log is not None:
            log.append((method, url, payload, token))
        if method == "POST":
            platform = next(p for p, a in ACTORS.items() if a.actor_id in url)
            if platform == fail:
                raise RuntimeError("boom")
            return {"data": {"id": f"run-{platform}", "status": "RUNNING", "defaultDatasetId": f"ds-{platform}"}}
        if "/actor-runs/" in url:
            platform = url.rsplit("run-", 1)[1]
            return {"data": {"id": f"run-{platform}", "status": next(polls), "defaultDatasetId": f"ds-{platform}"}}
        platform = url.split("ds-", 1)[1].split("/", 1)[0]
        return rows(platform)

    return http


def test_scan_starts_polls_and_reads_each_platform(tmp_path):
    log = []
    client = ApifyClient(token="t0k", http=fake_http(log=log), poll_s=0)
    obs = scan(CFG, client, raw_dir=tmp_path)
    starts = [u for m, u, _, _ in log if m == "POST"]
    assert len([u for u in starts if "/runs" in u]) == 4  # 3 platforms + zepto product-URL pass
    assert all(tok == "t0k" for *_, tok in log)
    assert {o.platform for o in obs} == {"blinkit", "zepto", "instamart"}
    assert {"blinkit.json", "instamart.json", "zepto.json", "zepto_products.json"} <= {p.name for p in tmp_path.iterdir()}


def test_client_waits_through_running_and_fails_on_bad_status():
    ok = ApifyClient(token="t", http=fake_http(statuses=("RUNNING", "RUNNING", "SUCCEEDED")), poll_s=0)
    assert ok.run("zepto", {}) == rows("zepto")
    bad = ApifyClient(token="t", http=fake_http(statuses=("FAILED",)), poll_s=0)
    with pytest.raises(RuntimeError, match="FAILED"):
        bad.run("zepto", {})
    slow = ApifyClient(token="t", http=fake_http(statuses=("RUNNING",)), poll_s=0, max_polls=3)
    with pytest.raises(RuntimeError, match="still running"):
        slow.run("zepto", {})


def test_zepto_second_pass_asks_for_every_product_url_at_every_location():
    first = normalize("zepto", rows("zepto"), brand="Farmley")
    payload = zepto_product_pass(first, CFG)
    assert payload["startUrls"] == [{"url": "https://www.zepto.com/pn/x/pvid/v1"}]
    assert payload["locations"] == list(CFG.locations) and payload["searchQueries"] == []


def test_units_left_and_short_location_label():
    z = normalize("zepto", rows("zepto"), brand="Farmley")
    assert z[0].units_left == 10 and z[1].units_left == 0
    assert short_location("Rohini, Sector 2, Rama Krishna Puram, New Delhi, Delhi, India") == "Rohini, Sector 2"
    assert short_location("Saket") == "Saket"


def test_scan_keeps_going_when_one_platform_fails(tmp_path):
    obs = scan(CFG, ApifyClient(token="t", http=fake_http(fail="zepto"), poll_s=0), raw_dir=tmp_path)
    assert {o.platform for o in obs} == {"blinkit", "instamart"}
    assert "boom" in (tmp_path / "zepto.error.txt").read_text()


def test_cli_dry_run_spends_nothing(monkeypatch):
    from vendor_operator.shelfscan import run
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    r = run(["--brand", "Farmley", "--query", "makhana", "--dry-run", "--max-items", "100"])
    assert r["dry_run"] and r["max_cost_usd"] < 1
    assert set(r["requests"]) == {"blinkit", "zepto", "instamart"}


def test_cli_live_run_writes_heatmap_and_history(tmp_path, monkeypatch):
    from vendor_operator import shelfscan

    monkeypatch.setattr(shelfscan.ApifyClient, "from_env",
                        classmethod(lambda cls: cls("t", http=fake_http(), poll_s=0)))
    r = shelfscan.run(["--brand", "Farmley", "--query", "makhana", "--out", str(tmp_path)])
    run_dir = Path(r["run_dir"])
    assert (run_dir / "heatmap.html").exists() and (tmp_path / "history.csv").exists()
    assert r["out_of_stock_listings"] == 3 and r["platform_errors"] == []
    again = shelfscan.run(["--brand", "Farmley", "--query", "makhana", "--out", str(tmp_path),
                           "--from-raw", str(run_dir / "raw")])
    assert again["out_of_stock_listings"] == 3
    assert (run_dir / "raw" / "zepto_products.json").exists()


def test_cli_without_token_fails_cleanly(monkeypatch, capsys):
    from vendor_operator import shelfscan
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", ["shelfscan", "--brand", "B", "--query", "q"])
    with pytest.raises(SystemExit) as e:
        shelfscan.main()
    assert e.value.code == 1 and "APIFY_TOKEN" in capsys.readouterr().err
