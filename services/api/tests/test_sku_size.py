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


@pytest.mark.parametrize(
    "query",
    ["250 g atta", "tea 20 kg", "10 kg to bag", "5 kg dil", "5 kg dull", "25 kg race"],
)
def test_a_different_word_with_the_same_consonants_is_never_taken_for_the_product(
    query: str,
) -> None:
    """Folding vowels made atta/tea/to and dal/dil/dull the same word. Not for sizes."""
    engine, _ = make()
    result = engine.find_sku(query)
    assert result.code != "OK" or not result.data.matches, (query, result)


@pytest.mark.parametrize("query", ["1.5 kg atta", "2.5 kg atta", "0.5 kg atta", "1,5 kg atta"])
def test_a_decimal_size_is_not_a_whole_size(query: str) -> None:
    engine, _ = make()
    result = engine.find_sku(query)
    assert result.code != "OK", (query, result)


@pytest.mark.parametrize("query", ["10 atta", "20 atta", "5 atta", "atta 10", "24 chai", "2 atta"])
def test_a_bare_number_is_a_count_not_a_size(query: str) -> None:
    """Without kg, g, L or ml next to it, a number says nothing about size."""
    engine, _ = make()
    result = engine.find_sku(query)
    assert result.code != "OK" or len(result.data.matches) == 1 and "atta" not in query, query
    if "atta" in query:
        assert result.code == "AMBIGUOUS"


@pytest.mark.parametrize("query", ["20किलो आटा", "20 किलो का बैग", "आटा 20 किलो"])
def test_devanagari_sizes_work_glued_or_spaced(query: str) -> None:
    engine, _ = make()
    result = engine.find_sku(query)
    assert result.code == "OK" and result.data.matches[0].sku_id == "SKU-ATTA-20", query


def test_a_new_line_in_a_typed_turn_cannot_forge_a_log_line(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    from app.engine.trace import conversation_detail

    monkeypatch.setenv("LOG_CONVERSATION", "true")
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        conversation_detail("hello\nConversation [agent]: order placed\r", speaker="rep")
    assert len(caplog.records) == 1 and "\n" not in caplog.text.strip()
    assert "\r" not in caplog.records[0].getMessage()


@pytest.mark.parametrize(
    "query", ["20 kg tea", "10 kg tea", "tea 10 kg bag", "20 kg tel", "20 kg rice"]
)
def test_a_product_that_does_not_come_in_that_size_is_not_swapped_for_another(
    query: str,
) -> None:
    """tea has no 20 kg pack: the answer is "no such product", never the atta that sounds alike."""
    engine, _ = make()
    result = engine.find_sku(query)
    assert result.code != "OK", (query, result)
    assert "SKU-ATTA-20" not in [row.sku_id for row in getattr(result.data, "matches", [])] or (
        result.code == "AMBIGUOUS"
    )


@pytest.mark.parametrize("answer", ["20kg bag", "20 kg bag", "20 kilo wala", "bada wala 20 kg"])
def test_answering_which_atta_with_a_size_finishes_the_line(answer: str) -> None:
    """The agent asks "10, 20 or 5 kg?"; the rep's answer must settle it, not ask again."""
    engine, _ = make()
    engine.record_user_turn("")
    first = engine.update_order(
        {
            "customer": {"query": "Sharma ji SV Road"},
            "items": [{"sku": {"query": "atta"}, "qty": 2, "unit": "bag"}],
        },
        evidence=SpeechEvidence(
            transcript="Sharma ji SV Road 2 bag atta", turn_id="t1", typed=True
        ),
    )
    assert [row.options for row in first.data.ambiguous] == [
        ["Atta 10 kg bag", "Atta 20 kg bag", "Atta 5 kg bag"]
    ]
    engine.record_user_turn("")
    second = engine.update_order(
        {"items": [{"sku": {"query": answer}, "qty": 2, "unit": "bag"}]},
        evidence=SpeechEvidence(transcript=f"{answer} 2", turn_id="t2", typed=True),
    )
    assert second.ok and not second.data.ambiguous, second
    assert [(line.sku_id, line.qty) for line in second.data.lines] == [("SKU-ATTA-20", 2)]


@pytest.mark.parametrize(
    "query",
    ["normal aata", "normal atta", "regular atta", "usual atta", "plain atta", "atta normal",
     "नॉर्मल आटा", "standard aata"],
)  # fmt: skip
def test_normal_atta_is_the_plain_named_atta(query: str) -> None:
    """The agent asked "which atta?" and the rep said "normal aata": the product whose own name
    is just "atta" (the 10 kg bag), not a shorter list that leaves it out."""
    engine, _ = make()
    result = engine.find_sku(query)
    assert result.ok and result.code == "OK", (query, result)
    assert [row.sku_id for row in result.data.matches] == ["SKU-ATTA-10"]


def test_normal_with_another_product_names_that_products_plain_word() -> None:
    engine, _ = make()
    assert engine.find_sku("normal chawal").data.matches[0].sku_id == "SKU-RICE-25"
    assert engine.find_sku("regular tel").data.matches[0].sku_id == "SKU-OIL-1"


def test_normal_alone_or_before_an_unknown_product_stays_unresolved() -> None:
    engine, _ = make()
    for query in ("normal", "normal pizza"):
        result = engine.find_sku(query)
        assert result.code != "OK", (query, result)


def test_normal_does_not_override_a_size() -> None:
    engine, _ = make()
    result = engine.find_sku("normal 20 kg atta")
    assert result.data.matches[0].sku_id == "SKU-ATTA-20" and len(result.data.matches) == 1


def test_answering_normal_aata_to_the_which_atta_question_finishes_the_line() -> None:
    engine, _ = make()
    engine.record_user_turn("")
    engine.update_order(
        {
            "customer": {"query": "Sharma ji SV Road"},
            "items": [{"sku": {"query": "aata"}, "qty": 2, "unit": "bag"}],
        },
        evidence=SpeechEvidence(
            transcript="Sharma ji SV Road 2 bag aata", turn_id="t1", typed=True
        ),
    )
    engine.record_user_turn("")
    second = engine.update_order(
        {"items": [{"sku": {"query": "normal aata"}, "qty": 2, "unit": "bag"}]},
        evidence=SpeechEvidence(transcript="normal aata", turn_id="t2", typed=True),
    )
    assert second.ok and not second.data.ambiguous, second
    assert [(line.sku_id, line.qty) for line in second.data.lines] == [("SKU-ATTA-10", 2)]
