import json
from pathlib import Path

import pytest

from vendor_operator.storefront import (ACTORS, ApifyClient, ScanConfig, actor_input,
                                        estimate_cost_usd, normalize, scan)

FIX = Path(__file__).parent / "fixtures"


def rows(platform):
    return json.loads((FIX / f"{platform}_rows.json").read_text())


CFG = ScanConfig(brand="Farmley", queries=("makhana",),
                 locations=("Saket, New Delhi", "Rohini, New Delhi"), max_items_per_platform=200)


def test_blinkit_rows_normalise_and_filter_to_the_brand():
    obs = normalize("blinkit", rows("blinkit"), brand="Farmley")
    assert len(obs) == 3  # other brand and unserviceable location dropped
    first = obs[0]
    assert (first.platform, first.store_id, first.product_id) == ("blinkit", "30377", "111")
    assert first.in_stock and first.price == 99 and first.pack == "60 g"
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
    assert b["brand"] == "Farmley" and b["maxItems"] == 200 and b["locations"] == list(CFG.locations)
    z = actor_input("zepto", CFG)
    assert z["brands"] == ["Farmley"] and z["maxItems"] == 200
    i = actor_input("instamart", CFG)
    assert i["searchQueries"] == ["makhana"] and i["maxItems"] == 200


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
    assert cost == pytest.approx(sum(200 * a.usd_per_row + a.usd_per_start for a in ACTORS.values()))


def test_client_needs_a_token(monkeypatch):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="APIFY_TOKEN"):
        ApifyClient.from_env()


def test_scan_calls_each_actor_once_and_keeps_raw(tmp_path):
    calls = []

    def fake_post(url, payload, token):
        calls.append((url, payload, token))
        platform = next(p for p, a in ACTORS.items() if a.actor_id in url)
        return rows(platform)

    client = ApifyClient(token="t0k", post=fake_post)
    obs = scan(CFG, client, raw_dir=tmp_path)
    assert len(calls) == 3
    assert all("run-sync-get-dataset-items" in u and tok == "t0k" for u, _, tok in calls)
    assert {o.platform for o in obs} == {"blinkit", "zepto", "instamart"}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["blinkit.json", "instamart.json", "zepto.json"]


def test_scan_keeps_going_when_one_platform_fails(tmp_path):
    def flaky_post(url, payload, token):
        if ACTORS["zepto"].actor_id in url:
            raise RuntimeError("boom")
        platform = next(p for p, a in ACTORS.items() if a.actor_id in url)
        return rows(platform)

    obs = scan(CFG, ApifyClient(token="t", post=flaky_post), raw_dir=tmp_path)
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

    def fake_post(url, payload, token):
        return rows(next(p for p, a in ACTORS.items() if a.actor_id in url))

    monkeypatch.setattr(shelfscan.ApifyClient, "from_env", classmethod(lambda cls: cls("t", fake_post)))
    r = shelfscan.run(["--brand", "Farmley", "--query", "makhana", "--out", str(tmp_path)])
    run_dir = Path(r["run_dir"])
    assert (run_dir / "heatmap.html").exists() and (tmp_path / "history.csv").exists()
    assert r["out_of_stock_listings"] == 3 and r["platform_errors"] == []
    again = shelfscan.run(["--brand", "Farmley", "--query", "makhana", "--out", str(tmp_path),
                           "--from-raw", str(run_dir / "raw")])
    assert again["out_of_stock_listings"] == 3


def test_cli_without_token_fails_cleanly(monkeypatch, capsys):
    from vendor_operator import shelfscan
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", ["shelfscan", "--brand", "B", "--query", "q"])
    with pytest.raises(SystemExit) as e:
        shelfscan.main()
    assert e.value.code == 1 and "APIFY_TOKEN" in capsys.readouterr().err
