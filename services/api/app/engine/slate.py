"""The per-session order slate: small model patches merged into one server-side draft.

The model sends only what the rep said in the current turn. The slate keeps everything
earlier, resolves names and IDs against the catalog, and accepts a quantity only when the
rep's own words in the current turn contain that number.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from app.connectors.firestore import Record
from app.engine.confidence import SpeechEvidence
from app.engine.disambiguation import Candidate, ResolutionContext, resolve_entity
from app.engine.matching import contains, mass_unit, phonetic, tokens
from app.packs import ActionPack
from app.tool_models import EntityRefInput, UpdateItemInput, UpdateOrderInput

WINDOW = 3  # the current turn and the two before it
OPTION_LIMIT = 3

type Unbound = Literal["unheard", "unit", "limit"]


def _forms(text: str, pack: ActionPack) -> tuple[str, ...]:
    """Comparable word forms: spoken numbers as digits, units unified, scripts transliterated."""
    numbers = pack.lexicon["number_words"]
    return tuple(
        phonetic(str(numbers[word]) if isinstance(numbers.get(word), int) else word)
        for word in map(mass_unit, tokens(text))
    )


def spoken_counts(text: str, pack: ActionPack) -> set[int]:
    """Counts in the rep's words. A number before a mass unit is a pack size, not a count."""
    words = tuple(mass_unit(word) for word in tokens(text))
    number_words = pack.lexicon["number_words"]
    ambiguous = pack.lexicon["number_ambiguous"]["needs_unit_after"]
    assert isinstance(ambiguous, list)
    needs_unit = set(ambiguous)
    units = pack.lexicon["units"]
    unit_words = {
        word
        for unit, aliases in units.items()
        for label in [unit, *(aliases if isinstance(aliases, list) else [])]
        for word in tokens(label)
    }
    unit_words |= {f"{word}s" for word in unit_words}
    counts = set()
    for index, word in enumerate(words):
        following = words[index + 1] if index + 1 < len(words) else None
        value = int(word) if word.isdecimal() else number_words.get(word)
        if not isinstance(value, int) or following == "kg":
            continue
        if word in needs_unit and following not in unit_words:
            continue
        counts.add(value)
    return counts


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


def resolve_ref(
    pack: ActionPack,
    kind: Literal["customer", "sku"],
    ref: EntityRefInput,
    rows: list[Record],
    context: ResolutionContext,
    window: Sequence[SpeechEvidence],
    current: SpeechEvidence,
) -> Resolved:
    """Resolve a spoken name. An ID counts only with heard words that are in the window."""
    words = ref.heard if ref.id is not None else ref.query
    assert words is not None
    turn = _support(words, window, current, pack)
    if ref.id is not None and turn is None:
        return Resolved(problem="rejected")
    candidates = [Candidate.from_catalog(row, f"{kind}_id") for row in rows]
    resolution = resolve_entity(pack, kind, words, candidates, context)
    if not resolution.ranked:
        return Resolved(problem="not_found")
    top = resolution.ranked[0].candidate
    if resolution.decision == "proceed":
        if ref.id is not None and top.id != ref.id:
            return Resolved(problem="rejected")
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
        self.counts = spoken_counts(evidence.transcript or "", pack)
        limit = pack.lexicon["numbers"]["max_qty_per_line"]
        assert isinstance(limit, int)
        self.max_qty = limit

    def apply(self, patch: UpdateOrderInput) -> None:
        slate = self.slate
        slate.unplaced = ()
        slate.record_turn(self.evidence)
        if patch.customer is not None:
            self._customer(patch.customer)
        for item in patch.items or []:
            self._item(item)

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
                return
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
                unresolved = [ln for ln in slate.lines if ln.sku_id is None]
                target = unresolved[0] if len(unresolved) == 1 else None
        elif target is None:
            needing = [ln for ln in slate.lines if ln.qty is None or ln.unbound]
            only = needing if len(needing) == 1 else slate.lines if len(slate.lines) == 1 else []
            if len(only) != 1:
                slate.unplaced = tuple(ln.key for ln in slate.lines)
                return
            target = only[0]
        if item.remove or item.qty == 0:
            if target is not None:
                slate.lines = [ln for ln in slate.lines if ln.key != target.key]
            return
        if target is None:
            slate.counter += 1
            target = Line(key=f"L{slate.counter}")
            slate.lines.append(target)
        line = target
        if resolved is not None:
            if resolved.entity_id is not None:
                line = replace(line, sku_id=resolved.entity_id, options=(), sku_turn=resolved.turn)
            else:
                line = replace(line, sku_id=None, options=resolved.options, sku_turn=resolved.turn)
        line = self._qty(line, item)
        slate.lines = [line if ln.key == line.key else ln for ln in slate.lines]

    def _qty(self, line: Line, item: UpdateItemInput) -> Line:
        sku = self.skus.get(line.sku_id) if line.sku_id else None
        if item.unit is not None and sku is not None and item.unit != sku["unit"]:
            return replace(line, unbound="unit")
        if item.qty is None:
            return line
        if item.qty == line.qty:
            return replace(line, unbound=None)
        if item.qty > self.max_qty:
            return replace(line, unbound="limit")
        if item.qty not in self.counts:
            return replace(line, unbound="unheard")
        return replace(line, qty=item.qty, unbound=None, qty_turn=self.evidence)
