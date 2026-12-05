"""WhatsApp message text in the five rep-screen languages."""

import re

import pytest

from app.connectors.wa_text import (
    LANGUAGES,
    Line,
    normalize_language,
    owner_receipt,
    owner_request,
    retailer_cancellation,
    retailer_confirmation,
)

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
TAMIL = re.compile(r"[஀-௿]")
LINES = [
    Line("Atta 10 kg bag", 25, "bag", 10500),
    Line("Parle-G biscuits (12 packs)", 10, "case", 2400),
]


def request(language: str, **changes: object) -> str:
    args = {
        "approval_id": "AP-0007",
        "order_id": "A-1042",
        "customer": "Sharma General Store",
        "lines": LINES,
        "total": 12900,
        "reasons": ["CREDIT_LIMIT_EXCEEDED"],
        "projected": 46500,
        "limit": 40000,
        "rep": "R-01",
    } | changes
    return owner_request(language, **args)


def test_the_five_languages() -> None:
    assert LANGUAGES == ("en", "hi", "ta", "hinglish", "tanglish")


@pytest.mark.parametrize(
    ("value", "expected"),
    [("hi", "hi"), ("tanglish", "tanglish"), (None, "en"), ("fr", "en"), ("", "en"), (7, "en")],
)
def test_an_unknown_language_means_english(value: object, expected: str) -> None:
    assert normalize_language(value) == expected


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_owner_request_carries_every_fact_in_every_language(language: str) -> None:
    text = request(language)
    for fact in ("AP-0007", "A-1042", "Sharma General Store", "12,900", "46,500", "40,000", "R-01"):
        assert fact in text, f"{language} lacks {fact}"
    assert "25" in text and "10,500" in text and "2,400" in text
    assert "Atta 10 kg bag" in text and "Parle-G biscuits (12 packs)" in text


def test_the_owner_request_is_short_sections_not_one_run() -> None:
    text = request("en")
    sections = text.split("\n\n")
    assert len(sections) == 5  # who, items, total, why, rep
    lines = [line for line in text.splitlines() if line]
    assert 7 <= len(lines) <= 10
    assert all(len(line) <= 80 for line in lines)
    assert len(text) <= 1024  # WhatsApp's limit for a button message body


def test_labels_and_the_total_are_bold_and_every_asterisk_is_paired() -> None:
    for language in LANGUAGES:
        text = request(language)
        assert text.count("*") % 2 == 0
        assert re.search(r"^\*[^*]+\*$", text.splitlines()[0])  # the head
        assert any(line.startswith("*") and "12,900" in line for line in text.splitlines())


def test_a_name_with_formatting_marks_cannot_break_the_layout() -> None:
    text = request("en", customer="Ram *& _Sons_", lines=[Line("Atta *10* kg", 5, "bag", 100)])
    assert text.count("*") % 2 == 0 and "_Sons_" not in text and "Ram & Sons" in text


def test_the_script_matches_the_language() -> None:
    assert DEVANAGARI.search(request("hi")) and not TAMIL.search(request("hi"))
    assert TAMIL.search(request("ta")) and not DEVANAGARI.search(request("ta"))
    for language in ("en", "hinglish", "tanglish"):
        text = request(language)
        assert not DEVANAGARI.search(text) and not TAMIL.search(text)


def test_hinglish_and_tanglish_differ_from_english() -> None:
    assert len({request(code) for code in LANGUAGES}) == 5


def test_the_reason_is_named_in_words_and_a_duplicate_is_added() -> None:
    assert "credit limit" in request("en").lower()
    both = request("en", reasons=["CREDIT_LIMIT_EXCEEDED", "DUPLICATE_SUSPECTED"])
    assert "duplicate" in both.lower()
    assert "value" in request("en", reasons=["ORDER_VALUE_HIGH"]).lower()
    assert "quantity" in request("en", reasons=["QTY_ANOMALY"]).lower()


def test_a_calculated_line_keeps_its_basis() -> None:
    text = request("en", lines=[Line("Atta 10 kg bag", 25, "bag", 10500, "5 x 5 bags")])
    assert "5 x 5 bags" in text


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_owner_receipt(language: str) -> None:
    approved = owner_receipt(
        language, approval_id="AP-0007", order_id="A-1042", decision="approved", total=12900
    )
    assert "AP-0007" in approved and "A-1042" in approved and "12,900" in approved
    rejected = owner_receipt(
        language, approval_id="AP-0007", order_id="A-1042", decision="rejected", total=12900
    )
    assert "AP-0007" in rejected and rejected != approved
    expired = owner_receipt(
        language, approval_id="AP-0007", order_id="A-1042", decision="expired", total=12900
    )
    assert expired not in (approved, rejected)


def test_a_stuck_approval_is_not_called_confirmed() -> None:
    text = owner_receipt(
        "en", approval_id="AP-0007", order_id="A-1042", decision="approved_not_booked", total=12900
    )
    assert "not" in text.lower() and "confirmed" not in text.lower().replace("not confirmed", "")


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_retailer_confirmation(language: str) -> None:
    text = retailer_confirmation(
        language, customer="Sharma General Store", order_id="A-1042", lines=LINES, total=12900
    )
    for fact in ("A-1042", "Sharma General Store", "12,900", "10,500", "2,400"):
        assert fact in text
    assert "AP-" not in text and "credit" not in text.lower() and "46,500" not in text


def test_the_retailer_never_sees_internal_approval_or_credit_details() -> None:
    for language in LANGUAGES:
        text = retailer_confirmation(
            language, customer="X", order_id="A-1042", lines=LINES, total=12900
        )
        assert "approval" not in text.lower() and "limit" not in text.lower()


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_owner_is_told_when_the_rep_undoes_an_approved_order(language: str) -> None:
    text = owner_receipt(
        language, approval_id="AP-0007", order_id="A-1042", decision="undone", total=12900
    )
    assert "AP-0007" in text and "A-1042" in text and "12,900" in text
    assert text not in {
        owner_receipt(language, approval_id="AP-0007", order_id="A-1042", decision=d, total=12900)
        for d in ("approved", "rejected", "expired", "released")
    }


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_retailer_is_told_the_order_is_cancelled(language: str) -> None:
    text = retailer_cancellation(
        language, customer="Sharma General Store", order_id="A-1042", total=12900
    )
    assert "A-1042" in text and "Sharma General Store" in text and "12,900" in text
    assert text != retailer_confirmation(
        language, customer="Sharma General Store", order_id="A-1042", lines=LINES, total=12900
    )
    assert "AP-" not in text and "approval" not in text.lower() and "credit" not in text.lower()


def test_the_cancellation_script_matches_the_language() -> None:
    kwargs = {"customer": "X", "order_id": "A-1042", "total": 100}
    assert DEVANAGARI.search(retailer_cancellation("hi", **kwargs))
    assert TAMIL.search(retailer_cancellation("ta", **kwargs))
    for language in ("en", "hinglish", "tanglish"):
        text = retailer_cancellation(language, **kwargs)
        assert not DEVANAGARI.search(text) and not TAMIL.search(text)
