"""The per-session order slate: small model patches merged into one server-side draft.

The model sends only what the rep said in the current turn. The slate keeps everything
earlier, resolves names and IDs against the catalog, and accepts a quantity only when the
rep's own words in the current turn contain that number.
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from app.agent.evidence import is_affirmative
from app.connectors.firestore import Record
from app.engine.confidence import SpeechEvidence
from app.engine.disambiguation import Candidate, Resolution, ResolutionContext, resolve_entity
from app.engine.matching import (
    COVERED_NAME,
    MATCH_GAP,
    contains,
    filler_words,
    mass_unit,
    measure_unit,
    phonetic,
    singular,
    tokens,
    unknown_words,
)
from app.packs import ActionPack
from app.tool_models import EntityRefInput, UpdateItemInput, UpdateOrderInput

WINDOW = 6  # the current turn and the five before it
OPTION_LIMIT = 3

type Unbound = Literal["unheard", "unit", "limit"]


def _forms(text: str, pack: ActionPack) -> tuple[str, ...]:
    """Comparable word forms: spoken numbers as digits, units unified, scripts transliterated."""
    numbers = pack.lexicon["number_words"]
    letters = pack.lexicon.get("letter_names", {})
    return tuple(
        phonetic(
            str(numbers[word])
            if isinstance(numbers.get(word), int)
            else (letters.get(word) or [singular(word)])[0]
        )
        for word in _words(text)
    )


_NOT_A_COUNT = re.compile(r"[₹$]\s*\d+|(?<!\w)[+−-]\s*\d+|\d+(?:[.,:/–—-]\d+)+|\d+\s*%")


def _words(text: str) -> tuple[str, ...]:
    return tuple(mass_unit(word) for word in tokens(_NOT_A_COUNT.sub(" invalid ", text)))


def pack_size_digits(text: str, pack: ActionPack) -> str:
    """ "das kilo atta" -> "10 kilo atta": a spoken number right before a mass unit is a pack size.
    Words that are numbers only with a unit after them ("do") are left alone."""
    numbers = pack.lexicon["number_words"]
    ambiguous = set(pack.lexicon["number_ambiguous"]["needs_unit_after"])
    parts = text.split()
    return " ".join(
        str(numbers[part.lower()])
        if isinstance(numbers.get(part.lower()), int)
        and part.lower() not in ambiguous
        and index + 1 < len(parts)
        and measure_unit(parts[index + 1].lower()) in {"kg", "g", "l", "ml"}
        else part
        for index, part in enumerate(parts)
    )


def unit_words(pack: ActionPack, unit: str) -> set[str]:
    aliases = pack.lexicon["units"].get(unit, [])
    words = {
        word
        for label in [unit, *(aliases if isinstance(aliases, list) else [])]
        for word in tokens(label)
    }
    return words | {f"{word}s" for word in words}


@dataclass(frozen=True)
class Count:
    index: int
    value: int
    after: str | None


def counted(text: str, pack: ActionPack) -> list[Count]:
    """Whole counts in the rep's words, with their word positions.

    A number before a mass unit is a pack size. Amounts, signs, ranges, decimals, compound
    numbers ("twenty five") and fractions are not whole counts, so they count as nothing.
    """
    words = _words(text)
    number_words = pack.lexicon["number_words"]
    rules = pack.lexicon["number_ambiguous"]
    needs_unit, modifiers = set(rules["needs_unit_after"]), set(rules["modifiers"])
    every_unit = {word for unit in pack.lexicon["units"] for word in unit_words(pack, unit)}

    def number(word: str | None) -> int | None:
        if word is None:
            return None
        value = int(word) if word.isdecimal() else number_words.get(word)
        return value if isinstance(value, int) else None

    counts = []
    for index, word in enumerate(words):
        before = words[index - 1] if index else None
        after = words[index + 1] if index + 1 < len(words) else None
        value = number(word)
        if value is None or after == "kg" or "invalid" in (before, after):
            continue
        if number(before) is not None or number(after) is not None:
            continue
        if modifiers & {before, after}:
            continue
        if word in needs_unit and after not in every_unit:
            continue
        counts.append(Count(index, value, after))
    return counts


def spoken_counts(text: str, pack: ActionPack) -> set[int]:
    return {count.value for count in counted(text, pack)}


_BASIS_PART = re.compile(r"\d+|[/*+×÷-]")
_OPERATORS = {
    "/": "divided by",
    "÷": "divided by",
    "*": "times",
    "×": "times",
    "+": "plus",
    "-": "minus",
}


def spoken_numbers(text: str, pack: ActionPack) -> set[int]:
    """Every whole number in the rep's words, as digits or number words, with pack sizes too."""
    numbers = pack.lexicon["number_words"]
    found = {int(digits) for digits in re.findall(r"\d+", " ".join(tokens(text)))}
    found |= {value for word in tokens(text) if isinstance(value := numbers.get(word), int)}
    return found


def checked_basis(basis: str, qty: int, allowed: set[int]) -> str | None:
    """The spoken form of a calculation when it is built only from numbers the rep said (or the
    product name carries), is plain left-to-right arithmetic, and comes to `qty`. Else None.
    The words around the numbers ("kg", "bag") are dropped; the engine never repeats them."""
    parts = _BASIS_PART.findall(re.sub(r"[A-Za-z]+", " ", basis))
    if re.sub(r"\s+", "", re.sub(r"[A-Za-z]+", "", basis)) != "".join(parts):
        return None
    if len(parts) < 3 or len(parts) % 2 == 0:
        return None
    numbers, operators = parts[0::2], parts[1::2]
    if not all(p.isdecimal() for p in numbers) or any(o.isdecimal() for o in operators):
        return None
    if not {int(n) for n in numbers} <= allowed:
        return None
    value = int(numbers[0])
    for operator, operand in zip(operators, numbers[1:], strict=True):
        right = int(operand)
        if operator in "/÷":
            if right == 0 or value % right:
                return None
            value //= right
        elif operator in "*×":
            value *= right
        elif operator == "+":
            value += right
        else:
            value -= right
    if value != qty:
        return None
    return " ".join(_OPERATORS.get(p, p) for p in parts)


@dataclass(frozen=True)
class Resolved:
    entity_id: str | None = None
    options: tuple[str, ...] = ()
    turn: SpeechEvidence | None = None
    problem: Literal["not_found", "rejected"] | None = None


def _support(
    words: str, window: Sequence[SpeechEvidence], current: SpeechEvidence, pack: ActionPack
) -> SpeechEvidence | None:
    """The turn where the rep said these words, or the words themselves when they are spread
    across the window. Words nobody in the window said have no support."""
    target = _forms(words, pack)
    spoken = [(turn, _forms(turn.transcript, pack)) for turn in window if turn.transcript]
    for turn, forms in reversed(spoken):
        if contains(forms, target):
            return turn
    if target and set(target) <= {form for _, forms in spoken for form in forms}:
        return replace(current, transcript=words)
    return None


def _said_by_name(
    candidate: Candidate, window: Sequence[SpeechEvidence], pack: ActionPack
) -> SpeechEvidence | None:
    """The model sent a name the rep did not say (the catalog's "Sharma General Store" for the rep's
    "Sharma ji"). When the rep did say one of this entity's own names in a recent turn, that turn is
    the evidence; otherwise there is none."""
    names = [_forms(name, pack) for name in (candidate.name, *candidate.aliases)]
    for turn in reversed(window):
        forms = _forms(turn.transcript or "", pack)
        if any(name and contains(forms, name) for name in names):
            return turn
    return None


def _clear_lead(resolution: Resolution) -> bool:
    """The first match fits the words well (at least the score a covered name gets with one
    word set aside) and leads the second by a clear margin. A tie, as for "atta" between three
    sizes, never counts: the model may not choose for the rep. Without the floor, two products in
    one heard text ("dal tea") would be taken as the first."""
    top, rest = resolution.ranked[0], resolution.ranked[1:]
    return (
        resolution.decision == "ask_yes_no"
        and top.text_score >= COVERED_NAME - 0.1 - 1e-9
        and all(top.text_score - other.text_score >= MATCH_GAP for other in rest)
    )


def _only_filler_left(pack: ActionPack, rows: list[Record], words: str) -> bool:
    """Every word the catalog does not know is a polite filler. "Tata" or "mustard" could be a
    brand or a different product the catalog lacks; the engine cannot tell, so it asks."""
    return set(unknown_words(pack, rows, words)) <= filler_words(pack)


def resolve_ref(
    pack: ActionPack,
    kind: Literal["customer", "sku"],
    ref: EntityRefInput,
    rows: list[Record],
    context: ResolutionContext,
    window: Sequence[SpeechEvidence],
    current: SpeechEvidence,
) -> Resolved:
    """Resolve a spoken name. An ID counts only with heard words that are in the window; an ID
    sent without them is ignored and the query is resolved instead."""
    proven = ref.id is not None and ref.heard is not None
    words = ref.heard if proven else ref.query
    if words is None:
        return Resolved(problem="rejected")
    turn = _support(words, window, current, pack)
    if proven and turn is None:
        return Resolved(problem="rejected")
    candidates = [Candidate.from_catalog(row, f"{kind}_id") for row in rows]
    resolution = resolve_entity(pack, kind, pack_size_digits(words, pack), candidates, context)
    if not resolution.ranked:
        return Resolved(problem="not_found")
    top = resolution.ranked[0].candidate
    if resolution.decision == "proceed":
        if proven and top.id != ref.id:
            return Resolved(problem="rejected")
        return Resolved(entity_id=top.id, turn=turn or _said_by_name(top, window, pack) or current)
    if (
        kind == "sku"
        and proven
        and top.id == ref.id
        and _clear_lead(resolution)
        and _only_filler_left(pack, rows, pack_size_digits(words, pack))
    ):
        # (Products only: a retailer the catalog lacks must still be asked about.)
        # The model named the product, the rep's own words are in the transcript, and the matcher
        # puts that same product clearly first. Asking again would only repeat the rep's words.
        return Resolved(entity_id=top.id, turn=turn or current)
    options = tuple(row.candidate.id for row in resolution.ranked[:OPTION_LIMIT])
    return Resolved(options=options, turn=turn or current)


@dataclass(frozen=True)
class Line:
    key: str
    sku_id: str | None = None
    options: tuple[str, ...] = ()
    qty: int | None = None
    unbound: Unbound | None = None
    sku_turn: SpeechEvidence | None = None
    qty_turn: SpeechEvidence | None = None
    # False when several counts in one turn cannot be tied to this line (fail-safe re-ask).
    qty_assigned: bool = True
    # Set when the model worked the quantity out (D-79) instead of the rep saying the count.
    basis: str | None = None

    def status(self) -> Literal["ok", "missing_qty", "ambiguous", "not_found", "unbound_qty"]:
        if self.sku_id is None:
            return "ambiguous" if self.options else "not_found"
        if self.unbound is not None:
            return "unbound_qty"
        return "ok" if self.qty is not None else "missing_qty"


@dataclass
class Slate:
    customer_id: str | None = None
    customer_options: tuple[str, ...] = ()
    customer_turn: SpeechEvidence | None = None
    lines: list[Line] = field(default_factory=list)
    turns: deque[SpeechEvidence] = field(default_factory=lambda: deque(maxlen=WINDOW))
    counter: int = 0
    # Set during one update: the rep's quantity could not be tied to one line.
    unplaced: tuple[str, ...] = ()

    def record_turn(self, evidence: SpeechEvidence) -> None:
        if evidence.transcript and not (self.turns and self.turns[-1].turn_id == evidence.turn_id):
            self.turns.append(evidence)


class SlateMerge:
    """Apply one patch to a slate against a fixed catalog snapshot."""

    def __init__(
        self,
        slate: Slate,
        pack: ActionPack,
        customers: list[Record],
        skus: list[Record],
        customer_context: ResolutionContext,
        evidence: SpeechEvidence,
    ) -> None:
        self.slate = slate
        self.pack = pack
        self.customers = customers
        self.skus = {str(row["sku_id"]): row for row in skus}
        self.sku_rows = skus
        self.customer_context = customer_context
        self.evidence = evidence
        self.counted = counted(evidence.transcript or "", pack)
        self.counts = {count.value for count in self.counted}
        self.multi = False
        self.fresh: set[str] = set()  # lines this patch created: a later item must not adopt them
        limit = pack.lexicon["numbers"]["max_qty_per_line"]
        assert isinstance(limit, int)
        self.max_qty = limit

    def apply(self, patch: UpdateOrderInput) -> None:
        slate = self.slate
        slate.unplaced = ()
        slate.record_turn(self.evidence)
        if is_affirmative(self.evidence.transcript or ""):
            self._accept_single_suggestion()
        self.multi = sum(1 for item in patch.items or [] if item.qty) > 1
        if patch.customer is not None:
            self._customer(patch.customer)
        for item in patch.items or []:
            self._item(item)

    def _accept_single_suggestion(self) -> None:
        """D-80: a bare yes accepts a product the engine offered as the only match. It never
        picks between several, and the words it rests on are the ones the rep said earlier."""
        self.slate.lines = [
            replace(line, sku_id=line.options[0], options=())
            if line.sku_id is None and len(line.options) == 1
            else line
            for line in self.slate.lines
        ]

    def _customer(self, ref: EntityRefInput) -> None:
        slate = self.slate
        found = resolve_ref(
            self.pack,
            "customer",
            ref,
            self.customers,
            self.customer_context,
            self.slate.turns,
            self.evidence,
        )
        if found.entity_id is not None and found.entity_id != slate.customer_id:
            slate.customer_id, slate.customer_turn = found.entity_id, found.turn
            slate.customer_options = ()
        elif found.entity_id is not None:
            slate.customer_options = ()
        elif found.options:
            slate.customer_id, slate.customer_options = None, found.options

    def _item(self, item: UpdateItemInput) -> None:
        slate = self.slate
        by_key = {line.key: line for line in slate.lines}
        target = by_key.get(item.line) if item.line else None
        resolved = None
        if item.sku is not None:
            resolved = resolve_ref(
                self.pack,
                "sku",
                item.sku,
                self.sku_rows,
                ResolutionContext(),
                slate.turns,
                self.evidence,
            )
            if resolved.problem == "rejected":
                target = None  # a wrong id never edits the line it names; the item stays visible
            held = [
                ln
                for ln in slate.lines
                if ln.sku_id in resolved.options and ln.key not in self.fresh
            ]
            if resolved.entity_id is None and resolved.options:
                if target is not None and target.sku_id in resolved.options:
                    # A named line keeps its product when the word fits it ("L1 ... atta").
                    resolved = replace(resolved, entity_id=target.sku_id, options=())
                elif target is None and len(held) == 1:
                    # "atta 25 bag" with one atta line in the draft edits that line.
                    resolved = replace(resolved, entity_id=held[0].sku_id, options=())
            same = next(
                (
                    ln
                    for ln in slate.lines
                    if resolved.entity_id and ln.sku_id == resolved.entity_id
                ),
                None,
            )
            if same is not None:
                target = same
            elif target is None:
                # Only an ambiguous line is narrowed by a later item, and only when this item
                # resolves into that line's options. A not-found line stays until the model
                # names it with `line`, so an item the rep said is never replaced silently.
                narrowed = {resolved.entity_id, *resolved.options} - {None}
                unresolved = [
                    ln
                    for ln in slate.lines
                    if ln.sku_id is None and ln.key not in self.fresh and narrowed & set(ln.options)
                ]
                target = unresolved[0] if len(unresolved) == 1 else None
        elif target is None:
            lines = [ln for ln in slate.lines if ln.key not in self.fresh]
            needing = [ln for ln in lines if ln.qty is None or ln.unbound]
            only = needing if len(needing) == 1 else lines if len(lines) == 1 else []
            if len(only) != 1:
                slate.unplaced = tuple(ln.key for ln in slate.lines)
                return
            target = only[0]
        if item.remove or item.qty == 0:
            if target is not None:
                slate.lines = [ln for ln in slate.lines if ln.key != target.key]
            else:
                slate.unplaced = tuple(ln.key for ln in slate.lines)  # ask which item
            return
        if target is None:
            slate.counter += 1
            target = Line(key=f"L{slate.counter}")
            self.fresh.add(target.key)
            slate.lines.append(target)
        line = target
        if resolved is not None:
            if resolved.entity_id is not None:
                line = replace(line, sku_id=resolved.entity_id, options=(), sku_turn=resolved.turn)
            else:
                line = replace(line, sku_id=None, options=resolved.options, sku_turn=resolved.turn)
        line = self._qty(line, item)
        slate.lines = [line if ln.key == line.key else ln for ln in slate.lines]

    def _assigned(self, line: Line, item: UpdateItemInput) -> bool:
        """With several quantities in one turn, each must be the nearest count, followed by the
        product's own unit word, to where the rep said that product. Otherwise fail safe."""
        if not self.multi:
            return True
        sku = self.skus.get(line.sku_id) if line.sku_id else None
        ref = item.sku
        proven = ref is not None and ref.id is not None and ref.heard is not None
        words = (ref.heard if proven else ref.query) if ref else None
        if sku is None or words is None or item.qty is None:
            return False
        forms, target = _forms(self.evidence.transcript or "", self.pack), _forms(words, self.pack)
        start = next(
            (
                i
                for i in range(len(forms) - len(target) + 1)
                if forms[i : i + len(target)] == target
            ),
            None,
        )
        units = unit_words(self.pack, str(sku["unit"]))
        if start is None and target:
            return self._carried(line, item, units)
        if start is None or not target:
            return False
        end = start + len(target) - 1
        near = sorted(
            (min(abs(c.index - start), abs(c.index - end)), c.value)
            for c in self.counted
            if c.after in units
        )
        return bool(near) and near[0][1] == item.qty and (len(near) == 1 or near[0][0] < near[1][0])

    def _carried(self, line: Line, item: UpdateItemInput, units: set[str]) -> bool:
        """The product was named in an earlier turn ("atta", then "10 kilo wala", then "5 bag").
        Its count is the one number in this turn followed by the product's own unit word, and only
        when no other line in the order is sold in that unit, so the count cannot belong to
        another line."""
        others = [
            ln
            for ln in self.slate.lines
            if ln.key != line.key
            and ln.sku_id
            and unit_words(self.pack, str(self.skus[ln.sku_id]["unit"])) == units
        ]
        matching = [c for c in self.counted if c.after in units]
        return not others and len(matching) == 1 and matching[0].value == item.qty

    def _calculation(self, line: Line, item: UpdateItemInput) -> str | None:
        """The checked, speakable basis of a calculated quantity, or None to refuse it."""
        sku = self.skus.get(line.sku_id) if line.sku_id else None
        if item.basis is None or item.qty is None or sku is None:
            return None
        said = " ".join(turn.transcript or "" for turn in self.slate.turns)
        if not (self.evidence.transcript or "").strip():
            return None  # a system event has no rep words to calculate from
        allowed = spoken_numbers(pack_size_digits(said, self.pack), self.pack)
        allowed |= {int(n) for n in re.findall(r"\d+", str(sku["name"]))}
        return checked_basis(item.basis, item.qty, allowed)

    def _qty(self, line: Line, item: UpdateItemInput) -> Line:
        sku = self.skus.get(line.sku_id) if line.sku_id else None
        if item.unit is not None and sku is not None and item.unit != sku["unit"]:
            return replace(line, unbound="unit")
        if item.qty is None:
            return line
        if item.qty == line.qty:
            if item.qty not in self.counts:
                return replace(line, unbound=None)
            # The rep said it again: fresh evidence, so a pending re-ask can clear.
            return replace(
                line,
                unbound=None,
                qty_turn=self.evidence,
                qty_assigned=self._assigned(line, item),
                basis=None,
            )
        if item.qty > self.max_qty:
            return replace(line, unbound="limit")
        if item.qty not in self.counts:
            basis = self._calculation(line, item)
            if basis is None:
                return replace(line, unbound="unheard")
            # D-79: a calculated quantity. The read-back says how, the rep's yes accepts it, and
            # the limit above and the stock, credit and approval rules still apply.
            return replace(
                line,
                qty=item.qty,
                unbound=None,
                qty_turn=self.evidence,
                qty_assigned=True,
                basis=basis,
            )
        return replace(
            line,
            qty=item.qty,
            unbound=None,
            qty_turn=self.evidence,
            qty_assigned=self._assigned(line, item),
            basis=None,
        )
