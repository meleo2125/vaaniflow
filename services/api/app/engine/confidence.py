"""Score draft slots against independent speech evidence."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from math import isfinite
from typing import Literal

from pydantic import BaseModel, Field

from app.engine.matching import MATCH_GAP, Match
from app.packs.loader import ConfidencePolicy


@dataclass(frozen=True)
class SpeechEvidence:
    """Trusted turn evidence, including any item quantities independently corroborated."""

    transcript: str | None = None
    snr_db: float | None = None
    turn_id: str | None = None
    quantities: Mapping[str, int] = field(default_factory=dict)
    typed: bool = False

    def quantity_for(self, sku_id: str) -> int | None:
        value = self.quantities.get(sku_id)
        return value if type(value) is int else None


class ConfidenceSlot(BaseModel):
    slot: Literal["customer", "sku", "qty"]
    sku_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    confidence: float


def entity_signal(matches: list[Match], id_field: str, selected_id: str) -> float:
    if not matches or matches[0].record[id_field] != selected_id:
        return 0.0
    top = matches[0].score
    near_tie = len(matches) > 1 and top - matches[1].score <= MATCH_GAP
    return max(0.0, top - 0.2) if near_tie else top


def history_signal(qty: int, average: float | None) -> float:
    if average is None:
        return 0.7
    if 0.2 * average <= qty <= 3 * average:
        return 1.0
    return 0.5 if 0.1 * average <= qty <= 5 * average else 0.0


def snr_signal(db: float | None) -> float:
    if db is None or not isfinite(db) or db <= 0:
        return 0.0
    if db <= 5:
        return db / 10
    return min(1.0, 0.5 + (db - 5) / 20)


def confidence_score(
    policy: ConfidencePolicy,
    entity: float,
    agreement: float | None,
    history: float,
    snr_db: float | None,
    *,
    typed: bool = False,
) -> float:
    if agreement is None or not entity:
        return 0.0
    if not typed and (snr_db is None or not isfinite(snr_db)):
        return 0.0
    signals = {
        "entity_match": entity,
        "transcript_agreement": agreement,
        "history_plausibility": history,
        "snr": snr_signal(snr_db),
    }
    if typed:
        # Typed input has no microphone signal. Keep the relative evidence weights.
        del signals["snr"]
        weight = sum(policy.weights[name] for name in signals)
        return sum(policy.weights[name] * signal for name, signal in signals.items()) / weight
    return sum(policy.weights[name] * signal for name, signal in signals.items())
