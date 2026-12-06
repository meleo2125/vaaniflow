"""Corroborate explicit selling quantities without taking values from a tool call."""

import re

from app.connectors.firestore import Record
from app.engine.disambiguation import Candidate, ResolutionContext, resolve_entity
from app.engine.matching import mass_unit, phonetic, tokens
from app.packs import ActionPack

_NON_INTEGERS = re.compile(r"[₹$]\s*\d+|(?<!\w)[+−-]\s*\d+|\d+(?:[.,:/–—-]\d+)+|\d+\s*%")
_CORRECTIONS = {"nahi", "nahin", "nhi", "no", "नहीं"}
_ORDER_ENDINGS = (("kar", "do"), ("कर", "दो"), ("kardo",), ("likh", "do"), ("लिख", "दो"))
_YES = {
    ("haan",),
    ("han",),
    ("ha",),
    ("haa",),
    ("haa", "kardo"),
    ("haa", "kar", "do"),
    ("haan", "kardo"),
    ("haan", "kar", "do"),
    ("हाँ",),
    ("हाँ", "कर", "दो"),
    ("हां", "कर", "दो"),
    ("हां",),
    ("yes",),
    ("यस",),
    ("ஆம்",),
    ("yes", "confirm"),
    ("haan", "confirm", "karo"),
}
# A direct undo is the whole turn: an undo verb plus words that only soften or point at "this".
_UNDO_VERBS = {"undo", "cancel", "wapas", "कैंसिल", "कैंसल", "वापस"}
_UNDO_FILLER = {
    "kar", "karo", "kardo", "do", "please", "plz", "ji", "ye", "yeh", "is", "isko", "ise",
    "order", "abhi", "haan", "han", "ha", "haa", "ok", "okay",
    "कर", "करो", "दो", "जी", "ये", "इस", "इसको", "इसे", "ऑर्डर", "आर्डर", "अभी", "हां", "हाँ",
}  # fmt: skip


_YES_WORDS = {"haan", "han", "ha", "haa", "हाँ", "हां", "yes", "यस", "ஆம்"}
_CONFIRM_WORDS = {
    "confirm", "kar", "karo", "kardo", "do", "कर", "करो", "दो", "कंफर्म", "कन्फर्म", "कनफर्म",
}  # fmt: skip


def is_affirmative(text: str) -> bool:
    """A whole turn that is a yes: a yes word, alone or with "kar do" or "confirm".
    Anything else in the turn ("nahi", a number, a name) is not a yes."""
    if "?" in text or "？" in text:
        return False
    words = tokens(text)
    return words in _YES or (
        0 < len(words) <= 4
        and all(word in _YES_WORDS | _CONFIRM_WORDS for word in words)
        and any(word in _YES_WORDS for word in words)
    )


def is_undo_request(text: str) -> bool:
    """The rep's whole turn is an undo command for this order. "Both" or a name is not."""
    words = set(tokens(text))
    return (
        "?" not in text
        and "？" not in text
        and bool(words & _UNDO_VERBS)
        and words <= _UNDO_VERBS | _UNDO_FILLER
    )


def _units(pack: ActionPack, unit: str) -> set[str]:
    aliases = pack.lexicon["units"].get(unit, [])
    assert isinstance(aliases, list)
    return {word for label in [unit, *aliases] for word in tokens(label)} | {f"{unit}s"}


def _label_matches(words: tuple[str, ...], label: tuple[str, ...]) -> bool:
    if words == label:
        return True
    return (
        len(words) == len(label)
        and any("\u0900" <= char <= "\u097f" for word in words for char in word)
        and tuple(map(phonetic, words)) == tuple(map(phonetic, label))
    )


def _quantity_words(text: str) -> tuple[str, ...]:
    return tuple(map(mass_unit, tokens(_NON_INTEGERS.sub(" invalidnumber ", text))))


def _answer_words(text: str) -> tuple[str, ...]:
    words = _quantity_words(text)
    if words and words[0] in _CORRECTIONS:
        words = words[1:]
    for ending in _ORDER_ENDINGS:
        if words[-len(ending) :] == ending:
            return words[: -len(ending)]
    return words


def _is_quantity_reply(text: str, pack: ActionPack, unit: str) -> bool:
    words = _answer_words(text)
    allowed = _units(pack, unit) | {"kg", "ke", "के", "ka", "का", "invalidnumber"}
    return bool(words) and all(word.isdecimal() or word in allowed for word in words)


def _resolve_labels(
    pack: ActionPack, candidates: list[Candidate], labels: set[tuple[str, ...]]
) -> str | None:
    resolved = [
        resolve_entity(pack, "sku", " ".join(label), candidates, ResolutionContext())
        for label in sorted(labels)
    ]
    choices = {result.ranked[0].candidate.id for result in resolved if result.decision == "proceed"}
    if len(choices) == 1 and all(result.decision == "proceed" for result in resolved):
        return next(iter(choices))
    return None


def typed_quantities(
    text: str,
    pack: ActionPack,
    skus: list[Record],
    single_line: tuple[str, str] | None = None,
) -> dict[str, int]:
    """Accept integer + selling unit with a clear catalog label, or a single-line correction."""
    words = _quantity_words(text)
    max_qty = pack.lexicon["numbers"]["max_qty_per_line"]
    assert isinstance(max_qty, int)
    candidates = [Candidate.from_catalog(row, "sku_id") for row in skus]
    sku_units = {str(row["sku_id"]): _units(pack, str(row["unit"])) for row in skus}
    labels = sorted(
        {
            tuple(map(mass_unit, tokens(alias)))
            for candidate in candidates
            for alias in (candidate.id, candidate.name, *candidate.aliases)
            if tokens(alias)
        },
        key=lambda label: (-len(label), label),
    )
    amounts: dict[str, set[int]] = {}
    for index, word in enumerate(words[:-1]):
        if not word.isdecimal() or len(word) > len(str(max_qty)):
            continue
        qty, unit = int(word), words[index + 1]
        if not 0 <= qty <= max_qty:
            continue
        label_start = index + 2
        if words[label_start : label_start + 1] == ("of",):
            label_start += 1
        matches = [
            label
            for label in labels
            if _label_matches(words[label_start : label_start + len(label)], label)
        ]
        if not matches:
            matches = [
                label
                for label in labels
                if index >= len(label) and _label_matches(words[index - len(label) : index], label)
            ]
        if matches:
            span = len(matches[0])
            sku_id = _resolve_labels(
                pack, candidates, {label for label in matches if len(label) == span}
            )
            if sku_id is not None and unit in sku_units[sku_id]:
                amounts.setdefault(sku_id, set()).add(qty)
        elif (
            single_line
            and index == len(words) - 2
            and (index == 0 or (index == 1 and words[0] in _CORRECTIONS))
        ):
            sku_id, selling_unit = single_line
            if unit in _units(pack, selling_unit):
                amounts.setdefault(sku_id, set()).add(qty)
    return {sku_id: next(iter(values)) for sku_id, values in amounts.items() if len(values) == 1}


_CONSENT = {"haan", "han", "haa", "ha", "yes", "ok", "okay", "theek", "हाँ", "हां", "ஆம்"}
# Words that may surround a yes without changing it: "haan, maang lo", "ha ji bhej do".
_FILLER = {
    "maang",
    "mang",
    "lo",
    "kar",
    "karo",
    "do",
    "bhej",
    "bhejo",
    "ji",
    "sir",
    "please",
    "de",
    "dijiye",
    "approval",
    "मांग",
    "लो",
    "कर",
    "दो",
    "जी",
}


def is_consent(text: str) -> bool:
    """The whole reply is a yes, optionally with a few filler words. Anything else is not."""
    words = tokens(text)
    return "?" not in text and bool(set(words) & _CONSENT) and set(words) <= _CONSENT | _FILLER
