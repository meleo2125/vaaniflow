"""Corroborate explicit typed quantities without taking values from a tool call."""

import re

from app.connectors.firestore import Record
from app.engine.disambiguation import Candidate, ResolutionContext, resolve_entity
from app.engine.matching import tokens
from app.packs import ActionPack

_NON_INTEGERS = re.compile(r"[₹$]\s*\d+|(?<!\w)[+−-]\s*\d+|\d+(?:[.,:/–—-]\d+)+|\d+\s*%")
_CORRECTIONS = {"nahi", "nahin", "nhi", "no", "नहीं"}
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


def typed_quantities(
    text: str,
    pack: ActionPack,
    skus: list[Record],
    single_line: tuple[str, str] | None = None,
) -> dict[str, int]:
    """Accept integer + selling unit with a clear catalog label, or a single-line correction."""
    words = tokens(_NON_INTEGERS.sub(" invalidnumber ", text))
    max_qty = pack.lexicon["numbers"]["max_qty_per_line"]
    assert isinstance(max_qty, int)
    candidates = [Candidate.from_catalog(row, "sku_id") for row in skus]
    sku_units = {str(row["sku_id"]): _units(pack, str(row["unit"])) for row in skus}
    labels = sorted(
        {
            tokens(alias)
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
            label for label in labels if words[label_start : label_start + len(label)] == label
        ]
        if not matches:
            matches = [
                label
                for label in labels
                if index >= len(label) and words[index - len(label) : index] == label
            ]
        if matches:
            span = len(matches[0])
            resolved = [
                resolve_entity(pack, "sku", " ".join(label), candidates, ResolutionContext())
                for label in matches
                if len(label) == span
            ]
            choices = {
                result.ranked[0].candidate.id for result in resolved if result.decision == "proceed"
            }
            if len(choices) == 1 and all(result.decision == "proceed" for result in resolved):
                sku_id = next(iter(choices))
                if unit in sku_units[sku_id]:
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
