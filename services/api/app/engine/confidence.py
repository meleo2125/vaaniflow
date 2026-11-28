"""Score draft slots against independent speech evidence."""

import re
from dataclasses import dataclass
from functools import cache
from typing import Literal

from pydantic import BaseModel, Field

from app.engine.matching import MATCH_GAP, Match, phonetic, tokens
from app.packs.loader import ConfidencePolicy

_EN_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen"
).split()
_EN_TENS = "-- -- twenty thirty forty fifty sixty seventy eighty ninety".split()
_HI_NUMBERS = (
    "शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस "
    "बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस "
    "पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस "
    "सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ "
    "इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर "
    "पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्नासी अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी "
    "सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पंचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे"
).split()
_TA_ONES = "சுழியம் ஒன்று இரண்டு மூன்று நான்கு ஐந்து ஆறு ஏழு எட்டு ஒன்பது".split()
_TA_TEENS = (
    "பத்து பதினொன்று பன்னிரண்டு பதின்மூன்று பதினான்கு பதினைந்து பதினாறு பதினேழு பதினெட்டு பத்தொன்பது".split()
)
_TA_TENS = "-- -- இருபது முப்பது நாற்பது ஐம்பது அறுபது எழுபது எண்பது தொண்ணூறு".split()
_TA_TENS_JOIN = "-- -- இருபத்து முப்பத்து நாற்பத்து ஐம்பத்து அறுபத்து எழுபத்து எண்பத்து தொண்ணூற்று".split()
_TA_HUNDREDS = "-- நூறு இருநூறு முந்நூறு நானூறு ஐந்நூறு அறுநூறு எழுநூறு எண்ணூறு தொள்ளாயிரம்".split()
_TA_HUNDREDS_JOIN = (
    "-- நூற்று இருநூற்று முந்நூற்று நானூற்று ஐந்நூற்று அறுநூற்று எழுநூற்று எண்ணூற்று தொள்ளாயிரத்து"
).split()
_TA_VOWEL_SIGN = dict(zip("அஆஇஈஉஊஎஏஐஒஓஔ", ("", *"ாிீுூெேைொோௌ"), strict=True))


@dataclass(frozen=True)
class SpeechEvidence:
    """Final transcript and SNR supplied by the session, outside the tool arguments."""

    transcript: str | None = None
    snr_db: float | None = None
    turn_id: str | None = None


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
    if db is None or db <= 0:
        return 0.0
    if db <= 5:
        return db / 10
    return min(1.0, 0.5 + (db - 5) / 20)


def confidence_score(
    policy: ConfidencePolicy, entity: float, agreement: float, history: float, snr_db: float | None
) -> float:
    signals = {
        "entity_match": entity,
        "transcript_agreement": agreement,
        "history_plausibility": history,
        "snr": snr_signal(snr_db),
    }
    return sum(policy.weights[name] * signal for name, signal in signals.items())


def agreement(evidence: SpeechEvidence, *, matched: bool) -> float:
    return float(matched) if evidence.transcript and evidence.transcript.strip() else 0.5


def _english(number: int) -> str:
    if number < 20:
        return _EN_ONES[number]
    if number < 100:
        tens, ones = divmod(number, 10)
        return f"{_EN_TENS[tens]} {_EN_ONES[ones]}" if ones else _EN_TENS[tens]
    hundreds, rest = divmod(number, 100)
    prefix = f"{_EN_ONES[hundreds]} hundred"
    return f"{prefix} {_english(rest)}" if rest else prefix


def _hindi(number: int) -> str:
    if number < 100:
        return _HI_NUMBERS[number]
    hundreds, rest = divmod(number, 100)
    prefix = f"{_HI_NUMBERS[hundreds]} सौ"
    return f"{prefix} {_hindi(rest)}" if rest else prefix


def _tamil(number: int) -> str:
    if number < 10:
        return _TA_ONES[number]
    if number < 20:
        return _TA_TEENS[number - 10]
    if number < 100:
        tens, ones = divmod(number, 10)
        return f"{_TA_TENS_JOIN[tens]} {_TA_ONES[ones]}" if ones else _TA_TENS[tens]
    hundreds, rest = divmod(number, 100)
    return f"{_TA_HUNDREDS_JOIN[hundreds]} {_tamil(rest)}" if rest else _TA_HUNDREDS[hundreds]


def _hindi_word(word: str) -> str:
    latin = phonetic(word, collapse_vowels=False)
    return re.sub(r"ee|ii|aa|oo|uu", lambda m: {"e": "i", "o": "u"}.get(m[0][0], m[0][0]), latin)


def _join_tamil(words: tuple[str, ...]) -> str:
    joined = words[0]
    for word in words[1:]:
        if joined.endswith("ு") and word[0] in _TA_VOWEL_SIGN:
            joined = joined[:-1] + _TA_VOWEL_SIGN[word[0]] + word[1:]
        else:
            joined += word
    return joined


@cache
def _number_phrases(max_qty: int) -> tuple[dict[tuple[str, ...], int], dict[tuple[str, ...], int]]:
    literal: dict[tuple[str, ...], int] = {}
    hindi: dict[tuple[str, ...], int] = {}
    for number in range(max_qty + 1):
        english = _english(number)
        tamil = _tamil(number)
        literal[tokens(english)] = number
        literal[tokens(english.replace("hundred ", "hundred and "))] = number
        literal[tokens(tamil)] = number
        literal[(_join_tamil(tokens(tamil)),)] = number
        native = tokens(_hindi(number))
        literal[native] = number
        hindi[tuple(_hindi_word(word) for word in native)] = number
    # Keep the common spoken variants used in the seed and demo transcripts.
    if max_qty >= 25:
        literal[("pachchis",)] = literal[("pachees",)] = 25
    if max_qty >= 50:
        literal[("pachaas",)] = 50
    return literal, hindi


def heard_quantity(transcript: str, qty: int, max_qty: int) -> bool:
    words = tokens(transcript)
    literal, hindi = _number_phrases(max_qty)
    phonetics = tuple(_hindi_word(word) for word in words)
    max_words = max(map(len, literal))
    index = 0
    while index < len(words):
        if words[index].isdigit():
            if words[index] == str(qty):
                return True
            index += 1
            continue
        for end in range(min(index + max_words, len(words)), index, -1):
            number = literal.get(words[index:end])
            if number is None:
                number = hindi.get(phonetics[index:end])
            if number is not None:
                if number == qty:
                    return True
                index = end
                break
        else:
            index += 1
    return False
