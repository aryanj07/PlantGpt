"""Checks the INVT fault data file. Needs no database and no LLM key."""

from collections import Counter

from app.modules.rag.load_fault_codes import MANUALS, card_text, load_cards


def test_every_card_is_present_once() -> None:
    cards = load_cards()
    assert Counter(c["model"] for c in cards) == {"GD200A": 33, "GD20": 34, "GD350": 77}
    assert set(MANUALS) == {c["model"] for c in cards}
    assert len({(c["model"], c["code"]) for c in cards}) == 144
    assert len({c["code"] for c in cards}) == 78


def test_every_card_is_complete() -> None:
    for card in load_cards():
        label = f"{card['model']} {card['code']}"
        assert card["name"] and card["possible_causes"] and card["solutions"] and card["source_pages"], label
        assert (card["fault_type_no"] is None) == (card["record_type"] == "status"), label


def test_gd350_fault_numbers_have_no_gaps() -> None:
    numbers = [c["fault_type_no"] for c in load_cards() if c["model"] == "GD350" and c["fault_type_no"]]
    assert sorted(numbers) == list(range(1, 77))


def test_sto_codes_that_differ_only_by_case_stay_separate() -> None:
    names = {c["code"]: c["name"] for c in load_cards() if c["model"] == "GD350"}
    assert names["STo"] == "Mal-adjustment fault"
    assert names["STO"] == "Safe torque off"


def test_card_text_keeps_causes_fixes_and_page_together() -> None:
    card = next(c for c in load_cards() if (c["model"], c["code"]) == ("GD200A", "OL2"))
    text = card_text(card)
    for expected in ("GD200A", "OL2", "VFD overload", "Load too heavy.", "Increase ACC time.", "132-133"):
        assert expected in text
