from vendor_operator.run import run


def test_end_to_end_run_scores_the_workflows():
    result = run(cities=4, stores=6, skus=8, hours=72, seed=3)
    assert result["quality_ok"]
    assert result["rca_accuracy"] == 1.0
    assert result["false_alarms"] == 0
    assert result["pauses"] == 4
    assert result["ledger_verified"]
    assert result["universe"]["rows"] == 4 * 6 * 8 * 72
