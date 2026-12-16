from vendor_operator.models import Cause
from vendor_operator.simulate import generate


def test_generate_is_deterministic_for_a_seed():
    a, truth_a = generate(n_cities=3, stores_per_city=5, n_skus=6, hours=48, seed=7)
    b, truth_b = generate(n_cities=3, stores_per_city=5, n_skus=6, hours=48, seed=7)
    assert a == b
    assert truth_a == truth_b


def test_generate_emits_one_snapshot_per_store_sku_hour():
    ds, _ = generate(n_cities=2, stores_per_city=4, n_skus=5, hours=24, seed=1)
    assert len(ds.snapshots) == 2 * 4 * 5 * 24
    assert len(ds.stores) == 8


def test_generate_plants_every_root_cause_once():
    _, truth = generate(n_cities=3, stores_per_city=6, n_skus=8, hours=72, seed=3)
    assert sorted(c.value for c in truth.values()) == sorted(c.value for c in Cause)


def test_generate_rejects_too_small_a_universe():
    import pytest

    with pytest.raises(ValueError):
        generate(n_cities=1, stores_per_city=2, n_skus=2, hours=48, seed=1)
