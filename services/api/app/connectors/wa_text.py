"""WhatsApp message text in the five rep-screen languages (contracts/ws_protocol.md `start`).

Pure functions: text in, text out. The language is the one chosen on the rep screen and stored on
the approval, so a message sent hours later still uses it. An unknown value means English. The
Hindi, Tamil, Hinglish and Tanglish wording has not been read by a native speaker (D-90).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

LANGUAGES: Final = ("en", "hi", "ta", "hinglish", "tanglish")


@dataclass(frozen=True)
class Line:
    name: str
    qty: int
    unit: str
    amount: int
    basis: str | None = None


def normalize_language(value: object) -> str:
    return value if isinstance(value, str) and value in LANGUAGES else "en"


# Each language: the fixed words. {…} are filled by the functions below.
_WORDS: Final[dict[str, dict[str, str]]] = {
    "en": {
        "head": "Approval {approval_id} · Order {order_id}",
        "total": "Total: Rs {total}",
        "why": "Why: {reasons}",
        "credit": "Credit: Rs {projected} after this order (limit Rs {limit})",
        "rep": "Rep: {rep}",
        "calc": "calculated",
        "r_credit": "credit limit exceeded",
        "r_value": "high order value",
        "r_qty": "unusual quantity",
        "r_dup": "possible duplicate",
        "and": " and ",
        "ok": "{approval_id} approved. Order {order_id} confirmed (Rs {total}).",
        "no": "{approval_id} rejected. Order {order_id} was not placed.",
        "late": "{approval_id} expired with no answer. Order {order_id} was not placed.",
        "stuck": "{approval_id} approved, but order {order_id} is not confirmed yet (Rs {total}). "
        "Check DistroOS.",
        "released": "{approval_id} was approved, but order {order_id} could "
        "not be booked and was released.",
        "r_head": "Order confirmed",
        "r_order": "{customer}, order {order_id}",
        "r_thanks": "Thank you.",
        "undone": (
            "{approval_id}: the rep undid order {order_id} (Rs {total}). "
            "The retailer was told it is cancelled."
        ),
        "r_cancel": "Order cancelled",
        "r_sorry": "This order was cancelled. Please ask your sales rep if you have questions.",
    },
    "hinglish": {
        "head": "Approval {approval_id} · Order {order_id}",
        "total": "Kul: Rs {total}",
        "why": "Wajah: {reasons}",
        "credit": "Credit: is order ke baad Rs {projected} (limit Rs {limit})",
        "rep": "Rep: {rep}",
        "calc": "hisaab",
        "r_credit": "credit limit paar ho gayi",
        "r_value": "order ki value zyada hai",
        "r_qty": "quantity usual se alag hai",
        "r_dup": "duplicate order ka shak hai",
        "and": " aur ",
        "ok": "{approval_id} approve ho gaya. Order {order_id} confirm ho gaya (Rs {total}).",
        "no": "{approval_id} reject ho gaya. Order {order_id} nahi hua.",
        "late": "{approval_id} ka jawab nahi aaya, expire ho gaya. Order {order_id} nahi hua.",
        "stuck": "{approval_id} approve hua, par order {order_id} abhi confirm nahi hua "
        "(Rs {total}). DistroOS me dekhiye.",
        "released": "{approval_id} approve hua tha, par order {order_id} book nahi "
        "ho paya, isliye release kar diya.",
        "r_head": "Order confirm ho gaya",
        "r_order": "{customer}, order {order_id}",
        "r_thanks": "Shukriya.",
        "undone": (
            "{approval_id}: rep ne order {order_id} (Rs {total}) undo kar diya. "
            "Retailer ko cancel bata diya gaya."
        ),
        "r_cancel": "Order cancel ho gaya",
        "r_sorry": "Yeh order cancel kiya gaya hai. Sawal ho to apne sales rep se poochhiye.",
    },
    "hi": {
        "head": "अनुमति {approval_id} · ऑर्डर {order_id}",
        "total": "कुल: Rs {total}",
        "why": "कारण: {reasons}",
        "credit": "क्रेडिट: इस ऑर्डर के बाद Rs {projected} (सीमा Rs {limit})",
        "rep": "सेल्स रेप: {rep}",
        "calc": "हिसाब",
        "r_credit": "क्रेडिट सीमा पार हो गई",
        "r_value": "ऑर्डर की कीमत ज़्यादा है",
        "r_qty": "मात्रा सामान्य से अलग है",
        "r_dup": "दोहरे ऑर्डर का शक है",
        "and": " और ",
        "ok": "{approval_id} मंज़ूर हुआ। ऑर्डर {order_id} पक्का हो गया (Rs {total})।",
        "no": "{approval_id} नामंज़ूर हुआ। ऑर्डर {order_id} नहीं हुआ।",
        "late": "{approval_id} का जवाब नहीं आया, समय खत्म। ऑर्डर {order_id} नहीं हुआ।",
        "stuck": "{approval_id} मंज़ूर हुआ, पर ऑर्डर {order_id} अभी पक्का नहीं हुआ (Rs {total})। "
        "DistroOS में देखें।",
        "released": "{approval_id} मंज़ूर हुआ था, पर ऑर्डर {order_id} बुक नहीं "
        "हो पाया, इसलिए छोड़ दिया गया।",
        "r_head": "आपका ऑर्डर पक्का हो गया",
        "r_order": "{customer}, ऑर्डर {order_id}",
        "r_thanks": "धन्यवाद।",
        "undone": (
            "{approval_id}: रेप ने ऑर्डर {order_id} (Rs {total}) वापस ले लिया। "
            "रिटेलर को रद्द होने की सूचना दी गई।"
        ),
        "r_cancel": "ऑर्डर रद्द हो गया",
        "r_sorry": "यह ऑर्डर रद्द कर दिया गया है। सवाल हो तो अपने सेल्स रेप से पूछें।",
    },
    "tanglish": {
        "head": "Approval {approval_id} · Order {order_id}",
        "total": "Mothem: Rs {total}",
        "why": "Kaaranam: {reasons}",
        "credit": "Credit: indha order-ku apram Rs {projected} (limit Rs {limit})",
        "rep": "Rep: {rep}",
        "calc": "kanakku",
        "r_credit": "credit limit thaandiduchu",
        "r_value": "order value adhigam",
        "r_qty": "quantity vazhakkathai vida vera",
        "r_dup": "duplicate order-nu sandhegam",
        "and": " matrum ",
        "ok": "{approval_id} approve aayiduchu. Order {order_id} confirm aayiduchu (Rs {total}).",
        "no": "{approval_id} reject aayiduchu. Order {order_id} aagala.",
        "late": "{approval_id}-ku pathil varala, expire aayiduchu. Order {order_id} aagala.",
        "stuck": "{approval_id} approve aachu, aana order {order_id} innum confirm aagala "
        "(Rs {total}). DistroOS-la paarunga.",
        "released": "{approval_id} approve aachu, aana order {order_id} book "
        "aagala, adhanaala release pannittom.",
        "r_head": "Ungal order confirm aayiduchu",
        "r_order": "{customer}, order {order_id}",
        "r_thanks": "Nandri.",
        "undone": (
            "{approval_id}: rep order {order_id} (Rs {total}) undo pannitaanga. "
            "Retailer-ku cancel nu sollitom."
        ),
        "r_cancel": "Order cancel aayiduchu",
        "r_sorry": "Indha order cancel pannapattadhu. Ketkanum-na ungal sales rep-a kelunga.",
    },
    "ta": {
        "head": "ஒப்புதல் {approval_id} · ஆர்டர் {order_id}",
        "total": "மொத்தம்: Rs {total}",
        "why": "காரணம்: {reasons}",
        "credit": "கடன்: இந்த ஆர்டருக்குப் பிறகு Rs {projected} (வரம்பு Rs {limit})",
        "rep": "விற்பனைப் பிரதிநிதி: {rep}",
        "calc": "கணக்கு",
        "r_credit": "கடன் வரம்பு மீறப்பட்டது",
        "r_value": "ஆர்டர் மதிப்பு அதிகம்",
        "r_qty": "அளவு வழக்கத்தை விட வேறுபடுகிறது",
        "r_dup": "இரட்டை ஆர்டர் என்ற சந்தேகம்",
        "and": " மற்றும் ",
        "ok": "{approval_id} ஒப்புதல் கிடைத்தது. ஆர்டர் {order_id} உறுதியானது (Rs {total}).",
        "no": "{approval_id} நிராகரிக்கப்பட்டது. ஆர்டர் {order_id} செய்யப்படவில்லை.",
        "late": "{approval_id}-க்கு பதில் வரவில்லை, காலாவதியானது. ஆர்டர் {order_id} செய்யப்படவில்லை.",
        "stuck": "{approval_id} ஒப்புதல் கிடைத்தது, ஆனால் ஆர்டர் {order_id} இன்னும் உறுதியாகவில்லை "
        "(Rs {total}). DistroOS-ல் பாருங்கள்.",
        "released": "{approval_id} ஒப்புதல் கிடைத்தது, ஆனால் ஆர்டர் {order_id} "
        "பதிவாகவில்லை, எனவே விடுவிக்கப்பட்டது.",
        "r_head": "உங்கள் ஆர்டர் உறுதியானது",
        "r_order": "{customer}, ஆர்டர் {order_id}",
        "r_thanks": "நன்றி.",
        "undone": (
            "{approval_id}: பிரதிநிதி ஆர்டர் {order_id} (Rs {total}) ஐ திரும்பப் பெற்றார். "
            "வியாபாரிக்கு ரத்து எனத் தெரிவிக்கப்பட்டது."
        ),
        "r_cancel": "ஆர்டர் ரத்தானது",
        "r_sorry": "இந்த ஆர்டர் ரத்து செய்யப்பட்டது. கேள்விகள் இருந்தால் உங்கள் விற்பனைப் பிரதிநிதியிடம் கேளுங்கள்.",
    },
}

_REASON_KEYS: Final = {
    "CREDIT_LIMIT_EXCEEDED": "r_credit",
    "ORDER_VALUE_HIGH": "r_value",
    "QTY_ANOMALY": "r_qty",
    "DUPLICATE_SUSPECTED": "r_dup",
}
_RECEIPT_KEYS: Final = {
    "approved": "ok",
    "rejected": "no",
    "expired": "late",
    "approved_not_booked": "stuck",
    "released": "released",
    "undone": "undone",
}


def _plain(text: str) -> str:
    """A name from the records must not open or close WhatsApp formatting."""
    return text.translate({ord(mark): None for mark in "*_~`"})


def _bold(text: str) -> str:
    """WhatsApp bold. The whole line, or the label before the first colon when there is more."""
    return f"*{text}*"


def _label(text: str) -> str:
    """ "Why: credit limit exceeded" becomes "*Why:* credit limit exceeded"."""
    head, colon, rest = text.partition(":")
    return f"*{head}:*{rest}" if colon else text


def _line(words: dict[str, str], line: Line) -> str:
    basis = f" ({words['calc']}: {line.basis})" if line.basis else ""
    return f"• *{line.qty} {line.unit}* · {_plain(line.name)}{basis} · Rs {line.amount:,}"


_RECEIPT_MARKS: Final = {
    "approved": "✅",
    "rejected": "❌",
    "expired": "⏳",
    "approved_not_booked": "⚠️",
    "released": "⚠️",
    "undone": "↩️",
}


def _words(language: str) -> dict[str, str]:
    return _WORDS[normalize_language(language)]


def owner_request(
    language: str,
    *,
    approval_id: str,
    order_id: str,
    customer: str,
    lines: Sequence[Line],
    total: int,
    reasons: Sequence[str],
    projected: int,
    limit: int,
    rep: str,
) -> str:
    """The approval request the owner reads before tapping Approve or Reject."""
    words = _words(language)
    named = [words[_REASON_KEYS[code]] for code in reasons if code in _REASON_KEYS]
    sections = [
        [
            _bold(words["head"].format(approval_id=approval_id, order_id=order_id)),
            _plain(customer),
        ],
        [_line(words, line) for line in lines],
        [_bold(words["total"].format(total=f"{total:,}"))],
        [
            _label(words["why"].format(reasons=words["and"].join(named))),
            _label(words["credit"].format(projected=f"{projected:,}", limit=f"{limit:,}")),
        ],
        [words["rep"].format(rep=_plain(rep))],
    ]
    return "\n\n".join("\n".join(section) for section in sections)


def owner_receipt(
    language: str, *, approval_id: str, order_id: str, decision: str, total: int
) -> str:
    """One line to the owner after the decision, so the chat shows what the engine did."""
    words = _words(language)
    text = words[_RECEIPT_KEYS[decision]].format(
        approval_id=approval_id, order_id=order_id, total=f"{total:,}"
    )
    return f"{_RECEIPT_MARKS[decision]} {text}"


def retailer_confirmation(
    language: str, *, customer: str, order_id: str, lines: Sequence[Line], total: int
) -> str:
    """What the retailer receives once the order is booked: items and total, nothing internal."""
    words = _words(language)
    sections = [
        [
            f"✅ {_bold(words['r_head'])}",
            words["r_order"].format(customer=_plain(customer), order_id=order_id),
        ],
        [_line(words, line) for line in lines],
        [_bold(words["total"].format(total=f"{total:,}"))],
        [words["r_thanks"]],
    ]
    return "\n\n".join("\n".join(section) for section in sections)


def retailer_cancellation(language: str, *, customer: str, order_id: str, total: int) -> str:
    """Sent when an order the retailer was told about is undone."""
    words = _words(language)
    sections = [
        [
            f"❌ {_bold(words['r_cancel'])}",
            words["r_order"].format(customer=_plain(customer), order_id=order_id),
            words["total"].format(total=f"{total:,}"),
        ],
        [words["r_sorry"]],
    ]
    return "\n\n".join("\n".join(section) for section in sections)
