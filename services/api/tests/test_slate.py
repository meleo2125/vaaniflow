"""The per-session order slate: small model patches merge into one server-side draft."""

from itertools import count

import pytest

from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.packs import load_pack
from tests.test_engine_core import NOW, FixtureErp, discard_trace

ATTA = "SKU-ATTA-10"
ATTA20 = "SKU-ATTA-20"
PARLE = "SKU-PARLEG-12"


@pytest.fixture
def engine() -> OrderEngine:
    return OrderEngine(
        FixtureErp(),
        load_pack("distributor_orders"),
        session_id="slate",
        draft_id="DR-SLATE",
        route=4,
        clock=lambda: NOW,
        emit_trace=discard_trace,
    )


class Rep:
    """Feed one user turn at a time, as the typed gateway does."""

    def __init__(self, engine: OrderEngine) -> None:
        self.engine = engine
        self.turns = count(1)

    def says(self, text: str, patch: dict[str, object] | None = None, *, voice: bool = False):
        evidence = SpeechEvidence(
            transcript=text,
            turn_id=f"t{next(self.turns)}",
            typed=not voice,
            snr_db=20.0 if voice else None,
        )
        self.engine.record_user_turn("")
        return self.engine.update_order(patch or {}, evidence=evidence)


@pytest.fixture
def rep(engine: OrderEngine) -> Rep:
    return Rep(engine)


def item(query: str, qty: int | None = None, **extra: object) -> dict[str, object]:
    row: dict[str, object] = {"sku": {"query": query}, **extra}
    if qty is not None:
        row["qty"] = qty
    return row


# VC-002: quantity first, then the retailer. The draft must survive the Hindi genitive.
def test_vc002_items_first_asks_only_for_the_customer(rep: Rep) -> None:
    result = rep.says(
        "पांच बैग 10 किलो के आटे के",
        {"items": [item("10 kilo atta", 5, unit="bag")]},
    )
    assert result.ok
    data = result.data
    assert data.missing == ["customer"]
    assert [(line.sku_id, line.qty, line.status) for line in data.lines] == [(ATTA, 5, "ok")]
    assert data.speak is None
    assert data.next is not None and "retailer" in data.next
    assert rep.engine.draft is None


def test_vc002_customer_reply_completes_the_draft_and_reads_back(rep: Rep) -> None:
    rep.says("पांच बैग 10 किलो के आटे के", {"items": [item("10 kilo atta", 5, unit="bag")]})
    result = rep.says("शर्मा जी के लिए", {"customer": {"query": "Sharma ji"}})
    data = result.data
    assert result.ok and data.missing == [] and data.ambiguous == []
    assert data.state == "readback_pending"
    assert data.customer is not None and data.customer.customer_id == "C-001"
    assert data.total == 2100
    assert data.speak == "Sharma General Store: 5 bag Atta 10 kg bag, total Rs 2,100."
    draft = rep.engine.draft
    assert draft is not None and draft.readback_version == draft.version == 1


# VC-001 turns 1-3: one spoken order, a correction, then the confirmation.
def test_vc001_order_then_quantity_correction(rep: Rep) -> None:
    first = rep.says(
        "Sharma ji ke yahan paanch bag das kilo atta likh do",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 5, unit="bag")]},
    )
    assert first.data.total == 2100 and first.data.version == 1
    second = rep.says("nahi, chhe bag", {"items": [{"qty": 6, "unit": "bag"}]})
    assert second.ok and second.data.version == 2
    assert second.data.total == 2520
    assert second.data.speak == "Sharma General Store: 6 bag Atta 10 kg bag, total Rs 2,520."
    assert [line.qty for line in second.data.lines] == [6]


def test_correction_is_read_back_again_as_version_two(rep: Rep) -> None:
    rep.says(
        "Sharma ji ke yahan paanch bag das kilo atta likh do",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 5, unit="bag")]},
    )
    rep.says("nahi, chhe bag", {"items": [{"qty": 6}]})
    draft = rep.engine.draft
    assert draft is not None and draft.readback_version == draft.version == 2


# Regression: a pack size is not a count, and a count must be in this turn's words.
def test_pack_size_is_not_a_quantity(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji ke liye das kilo atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 10, unit="bag")]},
    )
    line = result.data.lines[0]
    assert line.status == "unbound_qty"
    assert result.data.speak is None and rep.engine.draft is None
    assert result.data.next is not None and "quantity" in result.data.next


def test_stale_quantity_is_not_applied(rep: Rep) -> None:
    rep.says(
        "Sharma ji paanch bag atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 5, unit="bag")]},
    )
    result = rep.says("nahi rukiye", {"items": [{"qty": 9}]})
    assert result.data.lines[0].qty == 5
    assert result.data.lines[0].status == "unbound_qty"
    assert result.data.speak is None


def test_resending_an_earlier_quantity_changes_nothing(rep: Rep) -> None:
    rep.says(
        "paanch bag das kilo atta",
        {"items": [item("10 kilo atta", 5, unit="bag")]},
    )
    result = rep.says("Sharma ji", {"customer": {"query": "Sharma ji"}, "items": [{"qty": 5}]})
    assert result.data.state == "readback_pending" and result.data.total == 2100


def test_do_in_an_order_ending_is_not_the_number_two(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji ke liye atta likh do",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 2, unit="bag")]},
    )
    assert result.data.lines[0].status == "unbound_qty"


def test_do_before_a_unit_is_the_number_two(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji do bag das kilo atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 2, unit="bag")]},
    )
    assert result.data.total == 840


def test_unit_must_match_the_product_selling_unit(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji paanch case das kilo atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 5, unit="case")]},
    )
    assert result.data.lines[0].status == "unbound_qty"
    assert result.data.next is not None and "bag" in result.data.next


# IDs are accepted only with the words the rep said, and those words must be in the window.
def test_id_without_heard_is_rejected(rep: Rep) -> None:
    result = rep.says("Sharma ji", {"customer": {"id": "C-001"}})
    assert not result.ok and result.code == "INVALID_STATE"


def test_id_with_matching_heard_words_binds(rep: Rep) -> None:
    result = rep.says("Sharma ji ke liye", {"customer": {"id": "C-001", "heard": "Sharma ji"}})
    assert result.data.customer is not None and result.data.customer.customer_id == "C-001"
    assert result.data.missing == ["items"]


def test_id_that_does_not_match_the_heard_words_is_not_bound(rep: Rep) -> None:
    result = rep.says("Sharma ji ke liye", {"customer": {"id": "C-003", "heard": "Sharma ji"}})
    assert result.data.customer is None
    assert result.data.next is not None and "retailer" in result.data.next


def test_id_with_words_nobody_said_is_not_bound(rep: Rep) -> None:
    result = rep.says("paanch bag atta", {"customer": {"id": "C-001", "heard": "Sharma ji"}})
    assert result.data.customer is None


def test_heard_words_from_an_earlier_turn_are_in_the_window(rep: Rep) -> None:
    rep.says("Sharma ji")
    result = rep.says("paanch bag atta", {"customer": {"id": "C-001", "heard": "Sharma ji"}})
    assert result.data.customer is not None and result.data.customer.customer_id == "C-001"


def test_unknown_id_is_not_bound(rep: Rep) -> None:
    result = rep.says("Zed ji", {"customer": {"id": "C-999", "heard": "Zed ji"}})
    assert result.data.customer is None


# Ambiguity and the golden path gate.
def test_ambiguous_retailer_lists_the_options_then_resolves(rep: Rep) -> None:
    result = rep.says(
        "Sharma ke yahan paanch bag das kilo atta",
        {"customer": {"query": "Sharma"}, "items": [item("10 kilo atta", 5)]},
    )
    assert result.data.ambiguous and result.data.ambiguous[0].slot == "customer"
    assert "Sharma General Store" in result.data.ambiguous[0].options
    assert result.data.speak is None
    resolved = rep.says("Sharma General Store", {"customer": {"query": "Sharma General Store"}})
    assert resolved.data.ambiguous == [] and resolved.data.state == "readback_pending"


def test_ambiguous_product_is_listed(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji paanch bag atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("atta", 5)]},
    )
    assert [a.slot for a in result.data.ambiguous] == ["L1"]
    assert result.data.lines[0].status == "ambiguous"
    assert result.data.speak is None


def test_product_never_named_is_not_found(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji paanch bag zzzz",
        {"customer": {"query": "Sharma ji"}, "items": [item("zzzz", 5)]},
    )
    assert result.data.lines[0].status == "not_found"


def test_item_without_quantity_asks_only_for_it(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji ke liye das kilo atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta")]},
    )
    assert result.data.lines[0].status == "missing_qty"
    assert result.data.missing == ["L1.qty"]
    assert result.data.next is not None and "quantity" in result.data.next


def test_golden_path_needs_owner_approval_and_no_read_back(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji pachchis bag das kilo atta aur das case Parle-G",
        {
            "customer": {"query": "Sharma ji"},
            "items": [item("10 kilo atta", 25, unit="bag"), item("Parle-G", 10, unit="case")],
        },
    )
    assert result.data.total == 12900
    assert result.data.requires_approval is True and result.data.speak is None
    assert result.data.credit is not None and result.data.credit.projected == 46500


# The slate persists, grows and shrinks.
def test_second_item_is_a_new_line_and_the_first_stays(rep: Rep) -> None:
    rep.says(
        "Sharma ji paanch bag das kilo atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 5)]},
    )
    result = rep.says("aur do case Parle-G", {"items": [item("Parle-G", 2, unit="case")]})
    assert [line.line for line in result.data.lines] == ["L1", "L2"]
    assert result.data.total == 2100 + 480


def test_zero_quantity_removes_the_named_line(rep: Rep) -> None:
    rep.says(
        "Sharma ji paanch bag das kilo atta aur do case Parle-G",
        {
            "customer": {"query": "Sharma ji"},
            "items": [item("10 kilo atta", 5), item("Parle-G", 2, unit="case")],
        },
    )
    result = rep.says("Parle-G hata do", {"items": [{"line": "L2", "remove": True}]})
    assert [line.sku_id for line in result.data.lines] == [ATTA]
    assert result.data.total == 2100


def test_qty_only_patch_with_two_lines_asks_which_line(rep: Rep) -> None:
    rep.says(
        "Sharma ji paanch bag das kilo atta aur do case Parle-G",
        {
            "customer": {"query": "Sharma ji"},
            "items": [item("10 kilo atta", 5), item("Parle-G", 2, unit="case")],
        },
    )
    result = rep.says("nahi, chhe", {"items": [{"qty": 6}]})
    assert result.data.ambiguous and result.data.ambiguous[0].slot == "line"
    assert result.data.lines[0].qty == 5


def test_changing_the_product_on_a_named_line(rep: Rep) -> None:
    rep.says(
        "Sharma ji paanch bag das kilo atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 5)]},
    )
    result = rep.says(
        "nahi bees kilo wala chhe bag",
        {"items": [{"line": "L1", "sku": {"query": "20 kilo atta"}, "qty": 6}]},
    )
    assert [(line.sku_id, line.qty) for line in result.data.lines] == [(ATTA20, 6)]
    assert result.data.total == 4920


def test_empty_patch_returns_the_current_draft(rep: Rep) -> None:
    rep.says(
        "Sharma ji paanch bag das kilo atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 5)]},
    )
    result = rep.says("kya hua")
    assert result.data.total == 2100 and result.data.version == 1


def test_an_unchanged_slate_does_not_bump_the_version(rep: Rep) -> None:
    rep.says(
        "Sharma ji paanch bag das kilo atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 5)]},
    )
    again = rep.says(
        "Sharma ji paanch bag das kilo atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 5)]},
    )
    assert again.data.version == 1


def test_quantity_limit_is_enforced(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji 900 bag das kilo atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 900)]},
    )
    assert result.data.lines[0].status == "unbound_qty"


# Review findings: a repeated quantity must reach re-validation; counts must stay on their line.
def test_repeating_an_anomalous_quantity_clears_the_re_ask(rep: Rep) -> None:
    first = rep.says(
        "Sharma ji 100 bag das kilo atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 100, unit="bag")]},
        voice=True,
    )
    assert [slot["slot"] for slot in first.data.low_confidence_slots] == ["qty"]
    again = rep.says("100 bag", {"items": [{"qty": 100, "unit": "bag"}]}, voice=True)
    assert again.data.low_confidence_slots == []
    assert again.data.requires_approval is True and again.data.speak is None


def test_counts_swapped_between_two_lines_are_not_corroborated(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji das bag Parle-G aur paanch bag chawal",
        {
            "customer": {"query": "Sharma ji"},
            "items": [item("Parle-G", 5, unit="case"), item("chawal", 10, unit="bag")],
        },
    )
    assert result.data.speak is None
    assert {slot["sku_id"] for slot in result.data.low_confidence_slots} >= {PARLE, "SKU-RICE-25"}


def test_two_lines_with_counts_next_to_their_own_products_read_back(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji teen bag chawal aur do case Parle-G",
        {
            "customer": {"query": "Sharma ji"},
            "items": [item("chawal", 3, unit="bag"), item("Parle-G", 2, unit="case")],
        },
    )
    assert result.data.low_confidence_slots == []
    assert result.data.speak is not None


def test_the_trace_records_what_the_model_asked_for(engine: OrderEngine) -> None:
    calls: list[tuple] = []
    engine.emit_trace = lambda *event: calls.append(event)
    patch = {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 8, unit="bag")]}
    Rep(engine).says("Sharma ji ke yahan 8 bag das kilo atta", patch)
    tool_call = next(c for c in calls if c[1] == "tool_call")
    assert tool_call[3] == "update_order"
    assert tool_call[6] == {"args": patch}


def test_an_unknown_item_is_not_overwritten_by_the_next_item_in_the_same_patch(
    rep: Rep,
) -> None:
    result = rep.says(
        "Sharma ji ke yahan 8 bag xyzzy namkeen aur 10 case Parle-G",
        {
            "customer": {"query": "Sharma ji"},
            "items": [item("xyzzy namkeen", 8, unit="bag"), item("Parle-G", 10, unit="case")],
        },
    )
    by_status = {line.status: line for line in result.data.lines}
    assert set(by_status) == {"not_found", "ok"}
    assert by_status["ok"].sku_id == PARLE and result.data.speak is None


@pytest.mark.parametrize(
    ("said", "sku"),
    [("das kilo atta", ATTA), ("bees kilo atta", ATTA20), ("10 kilo atta", ATTA)],
)
def test_a_spoken_pack_size_in_a_product_name_resolves(rep: Rep, said: str, sku: str) -> None:
    result = rep.says(
        f"Sharma ji ke yahan 3 bag {said}",
        {"customer": {"query": "Sharma ji"}, "items": [item(said, 3, unit="bag")]},
    )
    assert [line.sku_id for line in result.data.lines] == [sku]


def test_a_not_found_item_survives_a_different_item_in_a_later_turn(rep: Rep) -> None:
    first = rep.says(
        "Sharma ji ke yahan 8 bag xyzzy namkeen",
        {"customer": {"query": "Sharma ji"}, "items": [item("xyzzy namkeen", 8, unit="bag")]},
    )
    assert [line.status for line in first.data.lines] == ["not_found"]
    second = rep.says("aur 10 case Parle-G", {"items": [item("Parle-G", 10, unit="case")]})
    assert sorted(line.status for line in second.data.lines) == ["not_found", "ok"]
    assert second.data.speak is None


def test_the_model_can_replace_a_not_found_item_by_naming_its_line(rep: Rep) -> None:
    first = rep.says(
        "Sharma ji ke yahan 8 bag xyzzy namkeen",
        {"customer": {"query": "Sharma ji"}, "items": [item("xyzzy namkeen", 8, unit="bag")]},
    )
    key = first.data.lines[0].line
    second = rep.says(
        "nahi, 10 case Parle-G",
        {"items": [item("Parle-G", 10, unit="case", line=key)]},
    )
    assert [(ln.sku_id, ln.qty) for ln in second.data.lines] == [(PARLE, 10)]


def test_an_ambiguous_item_is_narrowed_by_the_next_turn(rep: Rep) -> None:
    first = rep.says(
        "Sharma ji ke yahan 3 bag atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("atta", 3, unit="bag")]},
    )
    assert [line.status for line in first.data.lines] == ["ambiguous"]
    second = rep.says("das kilo wala", {"items": [item("das kilo atta")]})
    assert [(ln.sku_id, ln.qty, ln.status) for ln in second.data.lines] == [(ATTA, 3, "ok")]


def test_a_quantity_only_item_cannot_overwrite_a_line_made_in_the_same_patch(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji ke yahan 8 bag xyzzy namkeen 10",
        {
            "customer": {"query": "Sharma ji"},
            "items": [item("xyzzy namkeen", 8, unit="bag"), {"qty": 10}],
        },
    )
    assert [(ln.qty, ln.status) for ln in result.data.lines] == [(8, "not_found")]
    assert result.data.speak is None


# What the live model really sent (traced): ids without heard words, and "atta" for a correction.
def test_an_unproven_id_next_to_a_query_resolves_by_the_query(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji ke yahan 8 bag das kilo atta",
        {
            "customer": {"query": "Sharma ji", "id": "C-001"},
            "items": [
                {"sku": {"query": "10 kilo atta", "id": "SKU-ATTA-10"}, "qty": 8, "unit": "bag"}
            ],
        },
    )
    assert result.ok and result.data.customer.customer_id == "C-001"
    assert [(ln.sku_id, ln.qty) for ln in result.data.lines] == [(ATTA, 8)]


def test_an_item_with_a_wrong_id_stays_visible_instead_of_vanishing(rep: Rep) -> None:
    result = rep.says(
        "Sharma ji ke yahan 3 bag das kilo atta",
        {
            "customer": {"query": "Sharma ji"},
            "items": [
                {
                    "sku": {"id": "SKU-OIL-1", "heard": "das kilo atta"},
                    "qty": 3,
                    "unit": "bag",
                }
            ],
        },
    )
    assert [ln.status for ln in result.data.lines] == ["not_found"]
    assert result.data.speak is None


def test_a_wrong_id_on_a_named_line_changes_nothing_and_stays_visible(rep: Rep) -> None:
    rep.says(
        "Sharma ji ke yahan 8 bag das kilo atta aur 10 case Parle-G",
        {
            "customer": {"query": "Sharma ji"},
            "items": [item("10 kilo atta", 8, unit="bag"), item("Parle-G", 10, unit="case")],
        },
    )
    result = rep.says(
        "tel 4 case",
        {
            "items": [
                {
                    "line": "L2",
                    "sku": {"id": "SKU-ATTA-10", "heard": "tel"},
                    "qty": 4,
                    "unit": "case",
                }
            ]
        },
    )
    by_line = {ln.line: ln for ln in result.data.lines}
    assert (by_line["L1"].sku_id, by_line["L1"].qty) == (ATTA, 8)
    assert (by_line["L2"].sku_id, by_line["L2"].qty) == (PARLE, 10)
    assert sorted(ln.status for ln in result.data.lines) == ["not_found", "ok", "ok"]
    assert result.data.speak is None


@pytest.mark.parametrize(
    "target",
    [
        {"sku": {"query": "zzzz"}},
        {"sku": {"id": "SKU-ATTA-10", "heard": "tel"}},
    ],
)
def test_a_remove_that_finds_nothing_is_reported_not_ignored(rep: Rep, target: dict) -> None:
    rep.says(
        "Sharma ji ke yahan 8 bag das kilo atta",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", 8, unit="bag")]},
    )
    result = rep.says("tel hata do", {"items": [{**target, "remove": True}]})
    assert [(ln.sku_id, ln.qty) for ln in result.data.lines] == [(ATTA, 8)]
    assert result.data.speak is None
    assert result.data.next is not None and "which" in result.data.next.lower()


def test_removing_an_existing_line_still_works(rep: Rep) -> None:
    rep.says(
        "Sharma ji ke yahan 8 bag das kilo atta aur 10 case Parle-G",
        {
            "customer": {"query": "Sharma ji"},
            "items": [item("10 kilo atta", 8, unit="bag"), item("Parle-G", 10, unit="case")],
        },
    )
    result = rep.says("Parle-G hata do", {"items": [{"sku": {"query": "Parle-G"}, "remove": True}]})
    assert [ln.sku_id for ln in result.data.lines] == [ATTA]


def test_atta_with_a_quantity_corrects_the_one_atta_line_in_the_draft(rep: Rep) -> None:
    rep.says(
        "Sharma ji ke yahan 8 bag das kilo atta aur 10 case Parle-G",
        {
            "customer": {"query": "Sharma ji"},
            "items": [item("10 kilo atta", 8, unit="bag"), item("Parle-G", 10, unit="case")],
        },
    )
    result = rep.says("Nahi, atta 25 bag", {"items": [item("atta", 25, unit="bag")]})
    assert [(ln.sku_id, ln.qty) for ln in result.data.lines] == [(ATTA, 25), (PARLE, 10)]
    assert result.data.total == 12900


def test_atta_stays_ambiguous_when_the_draft_has_two_atta_lines(rep: Rep) -> None:
    rep.says(
        "Sharma ji ke yahan 8 bag das kilo atta aur 2 bag bees kilo atta",
        {
            "customer": {"query": "Sharma ji"},
            "items": [item("10 kilo atta", 8, unit="bag"), item("20 kilo atta", 2, unit="bag")],
        },
    )
    result = rep.says("Nahi, atta 25 bag", {"items": [item("atta", 25, unit="bag")]})
    assert sorted(ln.status for ln in result.data.lines) == ["ambiguous", "ok", "ok"]
    assert result.data.speak is None


@pytest.mark.parametrize(
    "sku",
    [
        {"query": "atta", "heard": "atta"},
        {"id": "SKU-ATTA-10", "heard": "atta"},
        {"query": "atta", "id": "SKU-ATTA-10", "heard": "atta"},
    ],
)
def test_naming_a_line_with_an_ambiguous_word_keeps_its_product(rep: Rep, sku: dict) -> None:
    rep.says(
        "Sharma ji ke yahan 8 bag das kilo atta aur 10 case Parle-G",
        {
            "customer": {"query": "Sharma ji"},
            "items": [item("10 kilo atta", 8, unit="bag"), item("Parle-G", 10, unit="case")],
        },
    )
    result = rep.says(
        "Nahi, atta 25 bag",
        {"items": [{"line": "L1", "sku": sku, "qty": 25, "unit": "bag"}]},
    )
    assert [(ln.sku_id, ln.qty, ln.status) for ln in result.data.lines] == [
        (ATTA, 25, "ok"),
        (PARLE, 10, "ok"),
    ]
    assert result.data.total == 12900


@pytest.mark.parametrize(
    ("said", "quantity"),
    [
        ("pachees bag das kilo atta", 25),
        ("chaalis bag das kilo atta", 40),
        ("saath bag das kilo atta", 60),
        ("sattar bag das kilo atta", 70),
        ("assi bag das kilo atta", 80),
        ("nabbe bag das kilo atta", 90),
        ("साठ बैग दस किलो आटा", 60),
        ("सत्तर बैग दस किलो आटा", 70),
        ("பத்து பை das kilo atta", 10),
        ("இருபது bag das kilo atta", 20),
    ],
)
def test_more_spoken_numbers_are_accepted_as_the_rep_s_quantity(
    rep: "Rep", said: str, quantity: int
) -> None:
    result = rep.says(
        f"Sharma ji {said}",
        {"customer": {"query": "Sharma ji"}, "items": [item("10 kilo atta", quantity)]},
    )
    assert result.data.lines[0].qty == quantity and result.data.lines[0].status != "unbound_qty"
