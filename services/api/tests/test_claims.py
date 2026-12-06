"""U-41: the completion-claim detector and the ledger that says which claims are true."""

import pytest

from app.engine.claims import ClaimLedger, find_claim

PLACED = [
    "Order confirm ho gaya",
    "aapka order place ho gaya hai",
    "order save ho gaya",
    "order ho gaya",
    "Haan, aapka order ho gaya!",
    "your order is confirmed",
    "I have placed the order",
    "I've confirmed your order.",
    "the order is done",
    "Order A-1043 confirmed. Total Rs 12,900.",
    "Okay. Order placed.",
    "Sharma General Store ka order confirm kar diya gaya hai",
    "ஆர்டர் உறுதி செய்யப்பட்டது",
    "ஆர்டர் முடிந்தது",
    "order confirm aayiduchu",
    "ऑर्डर कन्फर्म हो गया",
    "आपका ऑर्डर A-1042 हो गया",
    "Order successfully placed",
    "Order A-1042 successfully confirm ho gaya",
    "Order A-1042 ho gaya, kuch aur chahiye?",
    "Aapka order ho gaya, total 12,900, kuch aur chahiye?",
    "Order ho gaya aur ab wapas bhi kar sakte hain.",
    "Order A-1042 confirmed and can be undone.",
    "Order confirmed and the stock will update.",
]
CANCELLED = [
    "Order cancel kar diya gaya hai",
    "The order was undone.",
    "your order has been cancelled",
    "Order A-1043 cancelled.",
    "order undo ho gaya",
    "order cancel ho gaya hai",
    "Order A-1042 ko cancel kar diya",
    "Order ko cancel kar diya gaya",
    "Order A-1042 ko wapas kar diya",
    "ऑर्डर A-1042 कैंसल हो गया",
]
NOT_CLAIMS = [
    "Order confirm karun?",
    "Confirm karun?",
    "kya main order confirm karun",
    "Shall I confirm the order?",
    "ஆர்டரை உறுதி செய்யவா?",
    "order ho jayega jab aap haan bolenge",
    "approval ho gaya",
    "readback ho gaya",
    "Order nahi hua",
    "Order abhi confirm nahi hua",
    "The order is not placed yet.",
    "No order has been placed.",
    "This draft needs owner approval. No order has been placed.",
    "Owner ne approval reject kar diya. Order nahi hua. Quantity kam karni hai?",
    "Owner ko WhatsApp bheja hai (AP-0007). Jawab aate hi bataunga.",
    "Owner approval chahiye. Projected outstanding Rs 46,500 exceeds limit Rs 40,000 "
    "Owner se approval maangu?",
    "Sharma General Store: 8 bag Atta 10 kg bag, total Rs 5,760. Confirm karun?",
    "Approval aa gaya. Total Rs 12,900. Confirm karun?",
    "I can place the order once you say yes.",
    "Do you want the order placed?",
    "Order cancel karna hai?",
    "Order cancel nahi hua",
    "Order saved as draft.",
    "Order A-1042 confirmed tha, ab undone hai.",
    "Kya order ho gaya hai, ya pehle read-back karu?",
    "Shall I confirm the order and place it?",
    "",
]


@pytest.mark.parametrize("text", PLACED)
def test_a_completed_order_claim_is_found(text: str) -> None:
    claim = find_claim(text)
    assert claim is not None and claim.kind == "placed"
    assert claim.phrase and claim.phrase.lower() in text.lower()


@pytest.mark.parametrize("text", CANCELLED)
def test_a_cancelled_order_claim_is_found(text: str) -> None:
    claim = find_claim(text)
    assert claim is not None and claim.kind == "cancelled"
    assert claim.phrase and claim.phrase.lower() in text.lower()


@pytest.mark.parametrize("text", NOT_CLAIMS)
def test_questions_future_negations_and_other_things_are_not_claims(text: str) -> None:
    assert find_claim(text) is None


def test_the_claim_found_is_the_one_in_the_unqualified_sentence() -> None:
    claim = find_claim("Order nahi hua. Par order confirm ho gaya hai.")
    assert claim is not None and claim.kind == "placed"


def test_a_claim_with_no_successful_tool_is_flagged() -> None:
    ledger = ClaimLedger()
    claim = ledger.unbacked("aapka order confirm ho gaya hai")
    assert claim is not None and claim.kind == "placed"
    assert ledger.unbacked("Order cancel kar diya gaya hai") is not None
    assert ledger.unbacked("Confirm karun?") is None


def test_a_failed_tool_backs_nothing() -> None:
    ledger = ClaimLedger()
    ledger.record("confirm_order", ok=False)
    ledger.record("undo_order", ok=False)
    assert ledger.unbacked("order confirm ho gaya") is not None
    assert ledger.unbacked("order cancel ho gaya") is not None


def test_a_confirm_backs_the_claim_until_the_draft_changes() -> None:
    ledger = ClaimLedger()
    ledger.record("confirm_order", ok=True)
    assert ledger.unbacked("Order A-1043 confirmed.") is None
    # The rep asks again later: the same fact is still true.
    assert ledger.unbacked("Haan, order confirm ho gaya hai") is None
    assert ledger.unbacked("Order cancel kar diya gaya hai") is not None
    ledger.record("update_order", ok=True)
    assert ledger.unbacked("order confirm ho gaya") is not None


def test_an_undo_backs_cancelled_and_withdraws_placed() -> None:
    ledger = ClaimLedger()
    ledger.record("confirm_order", ok=True)
    ledger.record("undo_order", ok=True)
    assert ledger.unbacked("The order was undone.") is None
    assert ledger.unbacked("Order confirm ho gaya") is not None


@pytest.mark.parametrize("tool", ["update_order", "upsert_draft", "edit_draft_line"])
def test_only_a_successful_draft_edit_withdraws_the_status(tool: str) -> None:
    ledger = ClaimLedger()
    ledger.record("confirm_order", ok=True)
    ledger.record(tool, ok=False)
    ledger.record("readback", ok=True)
    assert ledger.unbacked("order confirm ho gaya") is None
    ledger.record(tool, ok=True)
    assert ledger.unbacked("order confirm ho gaya") is not None


@pytest.mark.parametrize(
    "text",
    [
        "Abhi tak 13 order confirmed hain.",
        "Total 13 order confirmed hain",
        "Abhi tak 2 order confirm ho chuke hain",
    ],
)
def test_a_count_of_orders_is_not_a_claim_that_one_was_placed(text: str) -> None:
    assert find_claim(text) is None


@pytest.mark.parametrize(
    "text",
    ["Order A-1042 confirmed hai", "1 order confirm ho gaya", "Order confirmed. Total 13 bag."],
)
def test_a_real_claim_near_a_number_is_still_found(text: str) -> None:
    assert find_claim(text) is not None


def test_a_new_draft_order_ends_the_old_placed_status() -> None:
    ledger = ClaimLedger()
    ledger.record("confirm_order", ok=True)
    ledger.record("draft_order", ok=True)
    assert ledger.status is None
