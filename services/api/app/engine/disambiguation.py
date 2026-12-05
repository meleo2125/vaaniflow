"""Rank evidenced entity choices and choose how to clarify them."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Literal, Self, cast

from app.connectors.firestore import Record
from app.engine.matching import rank_customers, rank_skus, split_area, tokens
from app.packs import ActionPack

type EntityType = Literal["customer", "sku", "delivery", "pending_approval"]
type ResolutionDecision = Literal["proceed", "ask_yes_no", "ask_detail"]


@dataclass(frozen=True)
class Candidate:
    id: str
    name: str
    aliases: tuple[str, ...] = ()
    route: int | None = None
    area: str = ""

    @classmethod
    def from_catalog(cls, row: Record, id_field: str) -> Self:
        return cls(
            cast(str, row[id_field]),
            cast(str, row["name"]),
            tuple(cast(list[str], row["aliases"])),
            cast(int | None, row.get("route")),
            cast(str, row.get("area") or ""),
        )


@dataclass(frozen=True)
class ResolutionContext:
    route: int | None = None
    route_day: date | None = None
    day: date | None = None
    history: Mapping[str, int] = field(default_factory=dict)
    recency: Mapping[str, date] = field(default_factory=dict)
    last_mentioned: str | None = None
    usual_quantities: Mapping[str, int] = field(default_factory=dict)

    @property
    def active_route(self) -> int | None:
        return self.route if self.day is not None and self.route_day == self.day else None


@dataclass(frozen=True)
class RankedCandidate:
    candidate: Candidate
    score: float
    text_score: float
    on_route: bool


@dataclass(frozen=True)
class Resolution:
    ranked: list[RankedCandidate]
    margin: float
    decision: ResolutionDecision
    next: str


def _text_matches(
    pack: ActionPack,
    entity_type: EntityType,
    query: str,
    candidates: Sequence[Candidate],
) -> dict[str, tuple[float, bool]]:
    labels: list[Record] = [
        {"entity_id": candidate.id, "name": candidate.name, "aliases": list(candidate.aliases)}
        for candidate in candidates
    ]
    if entity_type == "sku":
        matches = rank_skus(pack, labels, query, id_field="entity_id")
    else:
        matches = rank_customers(pack, labels, query, None, id_field="entity_id")
    return {str(match.record["entity_id"]): (match.score, match.exact) for match in matches}


def _recency(context: ResolutionContext, candidate_id: str) -> float:
    last_seen = context.recency.get(candidate_id)
    if context.day is None or last_seen is None or last_seen > context.day:
        return 0.0
    return 1 / (1 + (context.day - last_seen).days)


def _next(decision: ResolutionDecision, entity_type: EntityType, qty: int | None) -> str:
    if decision == "ask_detail":
        return "Ask which entity the rep meant or request a more specific name or ID."
    if decision == "ask_yes_no":
        return "Name the top candidate, ask if it is the intended one, and wait for the answer."
    if entity_type == "sku" and type(qty) is int and qty > 0:
        return (
            f"Name this choice in the read-back. If the rep has not given a quantity, "
            f"suggest the usual quantity of {qty} and ask them to confirm it before setting it."
        )
    return "Proceed with the top match and name the choice in the read-back."


def resolve_entity(
    pack: ActionPack,
    entity_type: EntityType,
    query: str,
    candidates: Sequence[Candidate],
    context: ResolutionContext,
) -> Resolution:
    policy = pack.disambiguation[entity_type]
    weights = policy.weights
    words = tokens(query)
    if entity_type == "customer":
        # "SV Road wale Sharma ji": the area narrows the retailers, the rest is the name.
        area, rest = split_area(pack, words, {row.area for row in candidates if row.area})
        if area is not None:
            candidates = [row for row in candidates if row.area == area]
            query, words = " ".join(rest), rest
    exact_ids = [candidate for candidate in candidates if words and words == tokens(candidate.id)]
    if exact_ids:
        candidates = exact_ids
        text_matches = {candidate.id: (1.0, True) for candidate in exact_ids}
    else:
        text_matches = _text_matches(pack, entity_type, query, candidates) if words else {}

    history = max((context.history.get(row.id, 0) for row in candidates), default=0)
    ranked = []
    for row in candidates:
        if words and row.id not in text_matches:
            continue
        text, _ = text_matches.get(row.id, (0.0, False))
        on_route = context.active_route is not None and row.route == context.active_route
        frequency = max(0, context.history.get(row.id, 0)) / history if history > 0 else 0.0
        score = (
            weights.text * text
            + weights.route * on_route
            + weights.history * frequency
            + weights.recency * _recency(context, row.id)
            + weights.last_mentioned * (row.id == context.last_mentioned)
        )
        if score > 0:
            ranked.append(RankedCandidate(row, score, text, on_route))
    ranked.sort(
        key=lambda row: (
            -row.score,
            not row.on_route,
            not text_matches.get(row.candidate.id, (0.0, False))[1],
            row.candidate.id,
        )
    )
    if not ranked:
        return Resolution([], 0.0, "ask_detail", _next("ask_detail", entity_type, None))

    top = ranked[0]
    margin = round(top.score - (ranked[1].score if len(ranked) > 1 else 0.0), 12)
    runner_text = max((row.text_score for row in ranked[1:]), default=0.0)
    text_margin = round(top.text_score - runner_text, 12)
    decision: ResolutionDecision = "ask_detail"
    if (
        top.text_score >= policy.min_proceed_text
        and text_margin >= policy.proceed_margin
        and margin >= policy.proceed_margin
    ):
        decision = "proceed"
    elif margin >= policy.yes_no_margin:
        decision = "ask_yes_no"
    qty = context.usual_quantities.get(top.candidate.id)
    return Resolution(ranked, margin, decision, _next(decision, entity_type, qty))
