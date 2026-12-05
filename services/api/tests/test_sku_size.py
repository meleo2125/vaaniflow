"""A pack size said in any common way picks that size ("20kg bag", "atta 20 kilo").
Before, only the exact alias "20 kilo atta" did; the rest was "not found" or "which atta?"."""

import pytest

from app.engine.confidence import SpeechEvidence
from tests.test_area import make

ATTA_20 = [
    "20kg bag",
    "20 kg bag",
    "20KG bag",
    "20kg atta",
    "20 kilo atta",
    "20 kilo bag",
    "20 kilo ka bag",
    "atta 20kg",
    "atta 20 kilo",
    "bag 20 kg",
    "20 kg wala atta",
    "aata 20 kilo ka bag",
    "आटा 20 किलो",
    "bada atta",
]


@pytest.mark.parametrize("query", ATTA_20)
def test_a_twenty_kilo_bag_is_the_twenty_kilo_atta(query: str) -> None:
    engine, _ = make()
    result = engine.find_sku(query)
    assert result.ok and result.code == "OK", result
    assert result.data.matches[0].sku_id == "SKU-ATTA-20"
    assert not result.data.needs_disambiguation


@pytest.mark.parametrize(
    ("query", "sku"),
    [
        ("10kg bag", "SKU-ATTA-10"),
        ("atta 10 kilo", "SKU-ATTA-10"),
        ("5kg atta", "SKU-ATTA-5"),
        ("5kg dal", "SKU-DAL-5"),
        ("25 kg chawal", "SKU-RICE-25"),
    ],
)
def test_the_other_sizes_resolve_the_same_way(query: str, sku: str) -> None:
    engine, _ = make()
    result = engine.find_sku(query)
    assert result.ok and result.code == "OK", result
    assert result.data.matches[0].sku_id == sku


def test_a_size_both_atta_and_dal_come_in_still_asks_which() -> None:
    engine, _ = make()
    result = engine.find_sku("5 kg bag")
    assert result.code == "AMBIGUOUS"
    assert {row.sku_id for row in result.data.matches} == {"SKU-ATTA-5", "SKU-DAL-5"}


def test_another_size_is_never_offered_when_a_size_is_said() -> None:
    engine, _ = make()
    result = engine.find_sku("20 kg bag")
    assert [row.sku_id for row in result.data.matches] == ["SKU-ATTA-20"]


def test_without_a_size_atta_still_asks_which_one() -> None:
    engine, _ = make()
    for query in ("atta", "aata"):
        result = engine.find_sku(query)
        assert result.code == "AMBIGUOUS" and result.data.needs_disambiguation, query
        assert {row.sku_id for row in result.data.matches} >= {"SKU-ATTA-5", "SKU-ATTA-10"}


def test_a_size_that_is_not_sold_is_not_found() -> None:
    engine, _ = make()
    result = engine.find_sku("30 kg atta")
    assert not result.ok and result.code == "NOT_FOUND"


@pytest.mark.parametrize("query", ["2 bag atta", "10 bag atta", "3 bori atta"])
def test_a_count_before_bag_is_a_quantity_not_a_size(query: str) -> None:
    """The model should send only the product, but "10 bag atta" must not silently mean 10 kg."""
    engine, _ = make()
    result = engine.find_sku(query)
    assert {row.sku_id for row in result.data.matches} >= {
        "SKU-ATTA-5",
        "SKU-ATTA-10",
        "SKU-ATTA-20",
    }
    assert result.code == "AMBIGUOUS"


def test_a_whole_order_with_a_glued_size_makes_the_draft() -> None:
    engine, _ = make()
    engine.record_user_turn("")
    result = engine.update_order(
        {
            "customer": {"query": "Sharma ji SV Road"},
            "items": [{"sku": {"query": "20kg bag"}, "qty": 2, "unit": "bag"}],
        },
        evidence=SpeechEvidence(
            transcript="Sharma ji SV Road 20kg bag 2", turn_id="t1", typed=True
        ),
    )
    assert result.ok, result
    assert not result.data.ambiguous
    assert [(line.sku_id, line.qty) for line in result.data.lines] == [("SKU-ATTA-20", 2)]
