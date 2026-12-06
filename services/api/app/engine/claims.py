"""Completion-claim guard (PRD M9, D-51): did the agent say an order is done or cancelled?

The model may only say so after the engine has said so. `find_claim` reads the agent's own words;
`ClaimLedger` remembers what the engine actually did. A claim the ledger does not back is flagged.
The pattern list is small on purpose and tested against questions, offers and negations
(tests/test_claims.py, U-41). Tamil and Devanagari strings need a native reader before the test
set is frozen.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

type ClaimKind = Literal["placed", "cancelled"]

_FLAGS = re.IGNORECASE
_ORDER = r"(?:order|ऑर्डर|आर्डर)"
_ID = r"(?:\s+(?:id\s+)?[a-z]{1,2}-?\d{3,})?"
_SUBJECT = rf"{_ORDER}{_ID}(?:\s+ko)?"
_NOW = r"(?:successfully\s+)?"
_DONE = r"(?:confirm|confirmed|place|placed|save|book|booked|complete|completed|done)"
_UNDONE = r"(?:cancel|cancelled|canceled|undo|undone|reverse|reversed|wapas|return|returned)"
_BE = r"(?:(?:is|has\s+been|was|ka)\s+)?"

_PLACED = tuple(
    re.compile(pattern, _FLAGS)
    for pattern in (
        rf"\b{_SUBJECT}\s+{_BE}{_NOW}{_DONE}\b",
        rf"\b{_SUBJECT}\s+{_NOW}ho\s*(?:gaya|gya|gayi|chuka|chuki)\b",
        r"\b(?:placed|confirmed|saved|booked)\s+(?:the|your|this)\s+order\b",
        r"ஆர்டர்\s*(?:உறுதி\s*செய்யப்பட்டது|முடிந்தது|பதிவு\s*செய்யப்பட்டது|உறுதியானது)",
        rf"(?:ऑर्डर|आर्डर){_ID}\s*(?:(?:कन्फर्म|कंफर्म|प्लेस|सेव)\s*)?(?:हो\s*गया|हो\s*गई|कर\s*दिया)",
    )
)
_CANCELLED = tuple(
    re.compile(pattern, _FLAGS)
    for pattern in (
        rf"\b{_SUBJECT}\s+{_BE}{_NOW}{_UNDONE}\b",
        rf"(?:ऑर्डर|आर्डर){_ID}\s*(?:कैंसल|रद्द|वापस)",
        r"ஆர்டர்\s*ரத்து",
    )
)

# A clause that asks, offers, promises or denies is not a claim that something happened.
_KINDS: tuple[tuple[ClaimKind, tuple[re.Pattern[str], ...]], ...] = (
    ("placed", _PLACED),
    ("cancelled", _CANCELLED),
)
_NOT_A_CLAIM = re.compile(
    r"\b(?:not|never|nahi|nahin|nhi|illai)\b|\bno\s+order\b|n't\b|இல்லை|नहीं"
    r"|\b(?:kya|tha|thi|draft)\b"
    r"|\bkar(?:un|u|oon|na|ne|ni|enge|ungi|ein|e|en|du|doon|dun)\b|\bkar\s+sak"
    r"|\b(?:jayega|jaayega|jayegi|jaayegi|hoga|hogi|hone|jab|agar|baad|pehle)\b"
    r"|\b(?:will|shall|should|would|can|could|if|once|when|until|after|before|want)\b"
    r"|करूं|करूँ|करें|करना|होगा|जाएगा",
    _FLAGS,
)
_SENTENCE = re.compile(r"[^.!?\n।]+[.!?।]*")
# "13 order confirmed hain" counts orders, it does not say one was placed. "1 order" still can.
_COUNT_BEFORE = re.compile(r"(?<!\d)(?:[2-9]|\d{2,})\s+$")
# One idea per piece: "Order ho gaya aur wapas bhi kar sakte hain" holds a claim and an offer.
_CLAUSE = re.compile(r"[,;]|\b(?:and|aur|but|par|lekin)\b", _FLAGS)


@dataclass(frozen=True)
class Claim:
    kind: ClaimKind
    phrase: str


def claims(text: str) -> Iterator[Claim]:
    """Every completion claim in the agent's words, in order."""
    for sentence in _SENTENCE.findall(text):
        parts = _CLAUSE.split(sentence)
        if sentence.rstrip().endswith("?"):
            parts = parts[:-1]  # only the clause that is asked is a question
        for clause in parts:
            if _NOT_A_CLAIM.search(clause):
                continue
            for kind, patterns in _KINDS:
                for pattern in patterns:
                    if match := pattern.search(clause):
                        if _COUNT_BEFORE.search(clause[: match.start()]):
                            break
                        yield Claim(kind, match.group(0))
                        break


def find_claim(text: str) -> Claim | None:
    return next(claims(text), None)


_EDITS = frozenset({"draft_order", "update_order", "upsert_draft", "edit_draft_line"})


class ClaimLedger:
    """What the engine has done in this session, from tool results only."""

    def __init__(self) -> None:
        self.status: ClaimKind | None = None

    def record(self, tool: str, *, ok: bool) -> None:
        """Note a tool result. A new draft edit starts a different order, so the old status ends."""
        if not ok:
            return
        if tool == "confirm_order":
            self.status = "placed"
        elif tool == "undo_order":
            self.status = "cancelled"
        elif tool in _EDITS:
            self.status = None

    def unbacked(self, text: str) -> Claim | None:
        """The first claim in `text` that the engine's results do not support."""
        return next((claim for claim in claims(text) if claim.kind != self.status), None)


def _real_status(status: ClaimKind | None) -> str:
    return {
        None: "no order is confirmed in this session",
        "placed": "an order is confirmed in this session and still stands",
        "cancelled": "the last order in this session was cancelled",
    }[status]


def error_message(claim: Claim) -> str:
    """For the rep's screen (WS error FALSE_COMPLETION_CLAIM)."""
    if claim.kind == "placed":
        return (
            "The agent said the order is placed, but no confirm_order succeeded. It is NOT placed."
        )
    return "The agent said the order is cancelled, but no undo_order succeeded."


def model_correction(claim: Claim, status: ClaimKind | None) -> str:
    """The backend event that makes the model tell the rep the truth (voice)."""
    if claim.kind == "placed":
        return (
            "SYSTEM EVENT: you said the order is done but no confirm_order succeeded. "
            f"Tell the rep it is NOT placed and state the real status: {_real_status(status)}."
        )
    return (
        "SYSTEM EVENT: you said the order is cancelled but no undo_order succeeded. "
        f"Tell the rep nothing was cancelled and state the real status: {_real_status(status)}."
    )


def rep_correction(claim: Claim, status: ClaimKind | None) -> str:
    """The engine's own words, shown in place of a typed reply that made a false claim."""
    if claim.kind == "placed":
        return (
            "Order abhi place nahi hua. Read-back ke baad 'haan' bolne par hi order place hota hai."
        )
    if status == "placed":
        return (
            "Order cancel nahi hua, woh abhi bhi confirmed hai. Cancel ke liye 'wapas karo' bolein."
        )
    return "Koi order cancel nahi hua."
