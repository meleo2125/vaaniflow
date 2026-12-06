"""D-80: three ways a voice order stalled in the phone test: a plural word, a single suggested
product that a yes could never accept, and a low-confidence instruction the model cannot act on."""

import pytest

from app.engine.drafts import OrderEngine
from app.engine.matching import rank_skus, singular
from app.packs import load_pack
from tests.test_engine_core import NOW, FixtureErp, discard_trace
from tests.test_slate import Rep

PATEL = ("patel traders ke liye", {"customer": {"query": "Patel Traders"}})


@pytest.fixture
def rep() -> Rep:
    return Rep(
        OrderEngine(
            FixtureErp(),
            load_pack("distributor_orders"),
            session_id="dead",
            draft_id="DR-DEAD",
            route=4,
            clock=lambda: NOW,
            emit_trace=discard_trace,
        )
    )


def soap(query: str = "soap", qty: int = 5) -> dict[str, object]:
    return {"items": [{"unit": "case", "qty": qty, "sku": {"heard": query, "query": query}}]}


@pytest.mark.parametrize(
    ("word", "stem"),
    [
        ("soaps", "soap"),
        ("cases", "case"),
        ("noodles", "noodle"),
        ("glass", "glass"),
        ("das", "das"),
    ],
)
def test_a_plural_is_reduced_to_its_singular(word: str, stem: str) -> None:
    assert singular(word) == stem


def test_a_plural_product_word_finds_the_product() -> None:
    erp, pack = FixtureErp(), load_pack("distributor_orders")
    matches = rank_skus(pack, erp.list_skus(), "soaps")
    assert [m.record["sku_id"] for m in matches][:1] == ["SKU-SOAP-4"]


@pytest.mark.parametrize("query", ["soap", "soaps"])
def test_five_cases_of_soaps_reads_back_whichever_form_the_model_sends(
    rep: Rep, query: str
) -> None:
    rep.says(*PATEL)
    result = rep.says("5 cases of soaps", soap(query))
    assert result.data.lines[0].status == "ok"
    assert result.data.low_confidence_slots == []
    assert result.data.speak == "Patel Traders: 5 case Bath soap (4 pack, 48 case), total Rs 4,800."


def one_suggested_product(rep: Rep) -> None:
    rep.says(*PATEL)
    result = rep.says("5 case bath soap", soap("bath soap"))
    assert result.data.lines[0].status == "ambiguous"
    assert [a.options for a in result.data.ambiguous] == [["Bath soap (4 pack, 48 case)"]]


def test_a_single_suggestion_is_asked_as_a_yes_or_no_question(rep: Rep) -> None:
    one_suggested_product(rep)
    next_step = rep.engine.update_order({}).data.next
    assert next_step is not None
    assert "yes or no" in next_step and "Bath soap (4 pack, 48 case)" in next_step
    assert "empty patch" in next_step


@pytest.mark.parametrize("yes", ["haan", "Haan.", "yes", "ha"])
def test_the_reps_yes_accepts_the_single_suggested_product(rep: Rep, yes: str) -> None:
    one_suggested_product(rep)
    result = rep.says(yes, {})
    assert result.data.lines[0].status == "ok"
    assert result.data.speak == "Patel Traders: 5 case Bath soap (4 pack, 48 case), total Rs 4,800."


@pytest.mark.parametrize("answer", ["nahi", "haan bath soap nahi chahiye", "ek aur batao"])
def test_anything_but_a_bare_yes_leaves_the_suggestion_open(rep: Rep, answer: str) -> None:
    one_suggested_product(rep)
    assert rep.says(answer, {}).data.lines[0].status == "ambiguous"


def test_a_yes_never_picks_between_several_products(rep: Rep) -> None:
    rep.says(*PATEL)
    atta = {"items": [{"qty": 5, "unit": "bag", "sku": {"query": "atta", "heard": "atta"}}]}
    assert rep.says("5 bag atta", atta).data.lines[0].status == "ambiguous"
    assert rep.says("haan", {}).data.lines[0].status == "ambiguous"


def test_a_low_confidence_line_tells_the_model_what_to_ask_and_do(rep: Rep) -> None:
    rep.says(*PATEL)
    # The model reports a word the rep never said: the engine cannot corroborate it.
    result = rep.says("5 cases of tel", soap("soap"))
    assert result.data.low_confidence_slots
    next_step = result.data.next
    assert next_step is not None and "Bath soap (4 pack, 48 case)" in next_step
    assert "repeat" in next_step and "update_order" in next_step


def test_parle_g_sent_in_latin_is_supported_by_a_devanagari_transcript(rep: Rep) -> None:
    """The noise test heard "पार्ले जी" while the model sent "Parle G": the line was rejected and
    the rep was asked for the name again, even on clean audio."""
    result = rep.says(
        "शर्मा जी के यहां आठ बैग 10 किलो आटा और 10 केस पार्ले जी लिख दो।",
        {
            "customer": {"heard": "Sharma ji", "query": "Sharma ji"},
            "items": [
                {
                    "sku": {"id": "SKU-ATTA-10", "heard": "10 kilo atta", "query": "10 kilo atta"},
                    "qty": 8,
                    "unit": "bag",
                },
                {
                    "sku": {"id": "SKU-PARLEG-12", "heard": "Parle G", "query": "Parle-G"},
                    "qty": 10,
                    "unit": "case",
                },
            ],
        },
    )
    assert [line.status for line in result.data.lines] == ["ok", "ok"]


@pytest.mark.parametrize("spelling", ["केस", "केज", "केश"])
def test_a_recogniser_spelling_of_case_still_binds_the_quantity(rep: Rep, spelling: str) -> None:
    """A real voice session heard "10 केज पार्ले जी" (case as "kej"): the quantity was left unbound
    and the agent asked for the quantity and unit again although the draft was complete."""
    result = rep.says(
        f"शर्मा जी के यहां आठ बैग 10 किलो आटा। और 10 {spelling} पार्ले जी लिख दो।",
        {
            "customer": {"heard": "Sharma ji", "query": "Sharma ji"},
            "items": [
                {
                    "sku": {"id": "SKU-ATTA-10", "heard": "10 kilo atta", "query": "10 kilo atta"},
                    "qty": 8,
                    "unit": "bag",
                },
                {
                    "sku": {"id": "SKU-PARLEG-12", "heard": "Parle-G", "query": "Parle-G"},
                    "qty": 10,
                    "unit": "case",
                },
            ],
        },
    )
    assert result.data.low_confidence_slots == []


def test_an_order_spread_over_turns_after_an_address_question_reads_back(rep: Rep) -> None:
    """A real session: address question, "uska order likho atta ka", "10 kilo wala", then "5 bag aur
    10 case Parle-G". The draft was right but the agent asked again: the retailer was sent by its
    catalog name (the rep said "Sharma ji" five turns back) and the 5 had no product in its turn."""
    for text in [
        "शर्मा जी का एड्रेस क्या है?",
        "शिव मंदिर वाले।",
        "ठीक है, उनका ऑर्डर लिखो आटे का।",
        "10 किलो वाला।",
    ]:
        rep.says(text, voice=True)
    result = rep.says(
        "5 बैग कर दो। और पार्ले-जी के 10 केस कर दो।",
        {
            "customer": {"query": "Sharma General Store"},
            "items": [
                {"sku": {"query": "10 kilo atta"}, "unit": "bag", "qty": 5},
                {"sku": {"query": "Parle-G"}, "unit": "case", "qty": 10},
            ],
        },
        voice=True,
    )
    assert result.data.low_confidence_slots == []
    assert result.data.speak is not None and "5 bag Atta 10 kg bag" in result.data.speak


def test_a_count_with_no_product_stays_unassigned_when_two_lines_share_its_unit(rep: Rep) -> None:
    for text in ["शर्मा जी", "आटा", "चावल"]:
        rep.says(text, voice=True)
    result = rep.says(
        "5 बैग और 10 बैग",
        {
            "customer": {"query": "Sharma ji"},
            "items": [
                {"sku": {"query": "10 kilo atta"}, "unit": "bag", "qty": 5},
                {"sku": {"query": "rice 25 kg"}, "unit": "bag", "qty": 10},
            ],
        },
        voice=True,
    )
    assert result.data.speak is None
