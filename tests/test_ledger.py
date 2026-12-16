from vendor_operator.ledger import Ledger


def test_append_returns_new_ledger_and_keeps_old_unchanged():
    empty = Ledger()
    one = empty.append({"action": "pause_city", "campaign_id": "c1"})
    assert len(empty.entries) == 0
    assert len(one.entries) == 1
    assert one.entries[0].prev_hash == "0" * 64


def test_chain_verifies_and_detects_tampering():
    led = Ledger().append({"a": 1}).append({"a": 2}).append({"a": 3})
    assert led.verify()
    forged = Ledger(entries=(led.entries[0], led.entries[1]._replace_payload({"a": 99}), led.entries[2]))
    assert not forged.verify()


def test_rollback_token_is_unique_per_entry():
    led = Ledger().append({"a": 1}).append({"a": 1})
    assert led.entries[0].rollback_token != led.entries[1].rollback_token
