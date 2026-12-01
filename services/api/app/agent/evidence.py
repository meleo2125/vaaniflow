"""Corroborate explicit selling quantities without taking values from a tool call."""

import re
from dataclasses import dataclass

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
    ("ஆம்",),
    ("yes", "confirm"),
    ("haan", "confirm", "karo"),
}
_UNDO = {("undo",), ("wapas", "karo"), ("cancel", "karo"), ("वापस", "करो")}


def is_affirmative(text: str) -> bool:
    return "?" not in text and "？" not in text and tokens(text) in _YES


def is_undo_request(text: str) -> bool:
    return not text.rstrip().endswith("?") and tokens(text) in _UNDO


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


@dataclass(frozen=True)
class PendingQuantity:
    sku_id: str
    unit: str
    size: tuple[str, ...]
    transcript: str

    def is_quantity_reply(self, text: str, pack: ActionPack) -> bool:
        return _is_quantity_reply(text, pack, self.unit)

    def answer(self, text: str, pack: ActionPack) -> int | None:
        words = _answer_words(text)
        if self.size and words[:2] == self.size and words[2:3] in {("के",), ("ke",)}:
            words = words[3:]
        if len(words) != 2 or not words[0].isdecimal() or words[1] not in _units(pack, self.unit):
            return None
        limit = pack.lexicon["numbers"]["max_qty_per_line"]
        assert isinstance(limit, int)
        if len(words[0]) <= len(str(limit)) and (qty := int(words[0])) <= limit:
            return qty
        return None


@dataclass(frozen=True)
class PendingProduct:
    qty: int
    unit: str
    size: tuple[str, ...]
    transcript: str

    def resolve(self, text: str, pack: ActionPack, skus: list[Record]) -> PendingQuantity | None:
        words = _quantity_words(text)
        if self.size and not _package_sizes(words):
            text = f"{' '.join(self.size)} {text}"
        product = pending_quantity(text, pack, skus)
        if product and self.unit == product.unit and (not self.size or self.size == product.size):
            return product
        return None

    def is_quantity_reply(self, text: str, pack: ActionPack) -> bool:
        return _is_quantity_reply(text, pack, self.unit)


def _package_sizes(words: tuple[str, ...]) -> set[tuple[str, ...]]:
    return {
        (number, "kg")
        for number, unit in zip(words, words[1:], strict=False)
        if number.isdecimal() and unit == "kg"
    }


def pending_product(text: str, pack: ActionPack, skus: list[Record]) -> PendingProduct | None:
    """Keep a single explicitly spoken count separate from an unresolved product."""
    words = _quantity_words(text)
    if (
        "?" in text
        or "？" in text
        or set(words[1:]) & _CORRECTIONS
        or set(words) & {"not", "don", "mat", "मत", "cancel", "undo"}
    ):
        return None
    limit = pack.lexicon["numbers"]["max_qty_per_line"]
    assert isinstance(limit, int)
    units = {str(row["unit"]) for row in skus}
    counts = [
        (int(number), unit)
        for number, spoken_unit in zip(words, words[1:], strict=False)
        if number.isdecimal() and len(number) <= len(str(limit)) and 0 < int(number) <= limit
        for unit in sorted(units)
        if spoken_unit in _units(pack, unit)
    ]
    sizes = _package_sizes(words)
    if len(counts) != 1 or len(sizes) > 1:
        return None
    qty, unit = counts[0]
    return PendingProduct(qty, unit, next(iter(sizes), ()), text)


def pending_quantity(text: str, pack: ActionPack, skus: list[Record]) -> PendingQuantity | None:
    """Remember only a clear product independently present in the earlier transcript."""
    words = _quantity_words(text)
    candidates = [Candidate.from_catalog(row, "sku_id") for row in skus]
    spans = set()
    for candidate in candidates:
        for name in (candidate.name, *candidate.aliases):
            label = _quantity_words(name)
            if label:
                spans.update(
                    (start, start + len(label), label)
                    for start in range(len(words) - len(label) + 1)
                    if _label_matches(words[start : start + len(label)], label)
                )
    # A sized mention covers generic aliases inside it. Separate mentions still count.
    labels = {
        label
        for start, end, label in spans
        if not any(
            left <= start and end <= right and right - left > end - start
            for left, right, _ in spans
        )
    }
    sku_id = _resolve_labels(pack, candidates, labels)
    if sku_id is None:
        return None
    sizes = {size for label in labels for size in _package_sizes(label)}
    size = next(iter(sizes)) if len(sizes) == 1 else ()
    unit = next(str(row["unit"]) for row in skus if row["sku_id"] == sku_id)
    return PendingQuantity(sku_id, unit, size, text)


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
