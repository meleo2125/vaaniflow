"""Deterministic catalog lookup using spoken aliases and normalized phonetics."""

import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass

from rapidfuzz import fuzz

from app.connectors.firestore import Record
from app.packs import ActionPack

# POLICY_RULES.md uses the same score gap to penalize entity confidence.
MATCH_GAP = 0.1

_CONSONANTS = dict(
    zip(
        "कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह",
        "k kh g gh ng ch chh j jh ny t th d dh n t th d dh n p ph b bh m y r l v sh sh s h".split(),
        strict=True,
    )
)
_VOWELS = dict(zip("अआइईउऊऋएऐओऔ", "a aa i ii u uu ri e ai o au".split(), strict=True))
_MARKS = dict(zip("ािीुूृेैोौंँः्", "aa i ii u uu ri e ai o au n n h".split() + [""], strict=True))


def tokens(text: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    chars = []
    for char in normalized:
        digit = unicodedata.decimal(char, None)
        if digit is not None:
            chars.append(str(digit))
        else:
            chars.append(char if unicodedata.category(char)[0] in "LMN" else " ")
    return tuple("".join(chars).split())


def split_size(words: tuple[str, ...]) -> tuple[str, ...]:
    """Pull a glued size apart: "20kg" -> "20", "kg" ("kg20" -> "kg", "20")."""
    parts: list[str] = []
    for word in words:
        parts.extend(re.findall(r"\d+|\D+", word) if word.isalnum() else [word])
    return tuple(parts)


def _latin(word: str) -> str:
    parts = []
    for index, char in enumerate(word):
        if char in _CONSONANTS:
            parts.append(_CONSONANTS[char])
            if index + 1 < len(word) and word[index + 1] not in _MARKS:
                parts.append("a")
        else:
            parts.append(_VOWELS.get(char, _MARKS.get(char, char)))
    return "".join(parts)


def phonetic(word: str, *, transliterate: bool = True, collapse_vowels: bool = True) -> str:
    if transliterate:
        word = _latin(word)
    if not collapse_vowels:
        return word
    if word.isascii() and word.isalpha():
        consonants = re.sub(r"[aeiou]+", "", word)
        return re.sub(r"(.)\1+", r"\1", consonants) or word
    return word


def contains(words: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
    return bool(phrase) and any(
        words[index : index + len(phrase)] == phrase
        for index in range(len(words) - len(phrase) + 1)
    )


COVERED_NAME = 0.95  # a size was said and the words said and the product's own words coincide


@dataclass(frozen=True)
class Match:
    record: Record
    score: float
    exact: bool
    on_route: bool


def singular(word: str) -> str:
    """Drop a plural s so "soaps" and "cases" meet "soap" and "case" (ASCII words only)."""
    if len(word) > 3 and word.isascii() and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def mass_unit(word: str) -> str:
    return (
        "kg"
        if word in {"kg", "kilo", "kilos", "kilogram", "kilograms", "किलो", "किलोग्राम"}
        else word
    )


def _forms(pack: ActionPack, words: tuple[str, ...], *, customer: bool) -> tuple[str, ...]:
    rules = pack.lexicon.get("customers", {}).get("normalise", [])
    if customer:
        return tuple(
            phonetic(
                word,
                transliterate="devanagari_to_latin" in rules,
                collapse_vowels="collapse_vowels" in rules,
            )
            for word in words
        )

    units = pack.lexicon.get("units", {})
    canonical = {word: word for word in units}
    for unit, aliases in units.items():
        if isinstance(aliases, list):
            for alias in aliases:
                canonical.setdefault(alias, unit)
    return tuple(
        phonetic(mass_unit(canonical.get(word, canonical.get(singular(word), singular(word)))))
        for word in words
    )


def _rank(
    pack: ActionPack,
    records: list[Record],
    query: tuple[str, ...],
    *,
    customer: bool,
    route: int | None,
    id_field: str,
) -> list[Match]:
    if not query:
        return []
    query_form = _forms(pack, query, customer=customer)
    sizes = set() if customer else _asked_sizes(pack, query)
    joining = {phonetic(word) for word in linking_words(pack)}
    honorifics = pack.lexicon.get("customers", {}).get("honorifics", []) if customer else []
    honorific_forms = {phonetic(word) for word in honorifics}
    anchors = set(query_form) - honorific_forms
    cutoff = pack.matching.fuzzy_score_cutoff if pack.matching else 0.0
    matches = []
    for record in records:
        aliases = record["aliases"]
        assert isinstance(aliases, list)
        score = 0.0
        exact = False
        spoken = [
            tokens(alias) if customer else split_size(tokens(alias))
            for alias in [record["name"], *aliases]
        ]
        if sizes:
            # A size was said: a product that only comes in other sizes is not a candidate.
            numbers = {word for words in spoken for word in words if word.isdigit()}
            if numbers and numbers.isdisjoint(sizes):
                continue
        for words in spoken:
            form = _forms(pack, words, customer=customer)
            joined_honorific = (
                len(form) > 1 and form[-1] in honorific_forms and query_form == ("".join(form),)
            )
            full = query_form == form or joined_honorific
            partial = len(query) == 1 and query_form[0] in form
            if full or partial:
                # Score the matched span so a shared surname or size-less product stays ambiguous.
                matched = form if full and not joined_honorific else (query_form[0],)
                score = max(score, fuzz.ratio(" ".join(query_form), " ".join(matched)) / 100)
                exact = exact or query == words
            elif contains(form, query_form) or (
                len(query_form) == len(form) and not anchors.isdisjoint(form)
            ):
                score = max(score, fuzz.ratio(" ".join(query_form), " ".join(form)) / 100)
            if sizes and len(form) > 1 and set(form) <= set(query_form):
                # Everything the product is called was said, in any order, with filler words
                # between ("aata 20 kilo ka bag"): as sure as the exact name.
                score = max(score, COVERED_NAME)
        if sizes and len(query_form) > 1:
            # "20kg bag", "25 kg chawal": every word said is one of this product's own words.
            vocabulary = {word for words in spoken for word in _forms(pack, words, customer=False)}
            if {word for word in query_form if word not in joining} <= vocabulary:
                score = max(score, COVERED_NAME)
        if score > cutoff:
            matches.append(
                Match(record, score, exact, route is not None and record.get("route") == route)
            )
    return sorted(
        matches,
        key=lambda match: (
            -match.score,
            not match.on_route,
            not match.exact,
            match.record[id_field],
        ),
    )


def rank_customers(
    pack: ActionPack,
    records: list[Record],
    query: str,
    route: int | None,
    *,
    id_field: str = "customer_id",
) -> list[Match]:
    words = tokens(query)
    matches = _rank(pack, records, words, customer=True, route=route, id_field=id_field)
    rules = pack.lexicon.get("customers", {})
    if matches or "strip_honorifics" not in rules.get("normalise", []):
        return matches
    honorifics = {phonetic(word) for word in rules.get("honorifics", [])}
    stripped = tuple(word for word in words if phonetic(word) not in honorifics)
    return _rank(pack, records, stripped, customer=True, route=route, id_field=id_field)


def linking_words(pack: ActionPack) -> set[str]:
    """Hindi joining words ("wale", "ka", "ke") that carry no name or size."""
    return {
        word
        for phrase in pack.lexicon.get("customers", {}).get("area_words", [])
        for word in tokens(str(phrase))
    }


def split_area(
    pack: ActionPack,
    words: tuple[str, ...],
    areas: Collection[str],
    *,
    name_needed: bool = True,
) -> tuple[str | None, tuple[str, ...]]:
    """Find a known area in the spoken words. Returns the area and the words left once the area
    and its linking words ("wale", "ke") are taken out. "SV Road", "S V Road" and "एसवी रोड" all
    meet the area "SV Road". With `name_needed`, an area said alone is not used: nothing is left
    to match."""
    linking = linking_words(pack)
    for area in sorted(areas, key=lambda name: -len(tokens(name))):
        target = "".join(phonetic(word) for word in tokens(area))
        for size in range(min(len(words), 6), 0, -1):
            for start in range(len(words) - size + 1):
                if "".join(phonetic(word) for word in words[start : start + size]) == target:
                    rest = words[:start] + words[start + size :]
                    rest = tuple(word for word in rest if word not in linking)
                    return (area, rest) if rest or not name_needed else (None, words)
    return None, words


def _asked_sizes(pack: ActionPack, query: tuple[str, ...]) -> set[str]:
    """The numbers in a product query that name a size ("20 kg bag"). A count right before a
    count unit ("10 bag atta") is a quantity, not a size, and is left out."""
    units = pack.lexicon.get("units", {})
    counted = {
        word
        for unit, aliases in units.items()
        for word in (unit, *(aliases if isinstance(aliases, list) else []))
    }
    counted = {singular(word) for alias in counted for word in tokens(str(alias))} | counted
    return {
        word
        for index, word in enumerate(query)
        if word.isdigit() and not (index + 1 < len(query) and singular(query[index + 1]) in counted)
    }


def rank_skus(
    pack: ActionPack,
    records: list[Record],
    query: str,
    *,
    id_field: str = "sku_id",
) -> list[Match]:
    return _rank(
        pack, records, split_size(tokens(query)), customer=False, route=None, id_field=id_field
    )


def spoken_alias(transcript: str, name: str, aliases: list[str]) -> str | None:
    words = tuple(phonetic(mass_unit(singular(word))) for word in tokens(transcript))
    ordered = sorted([name, *aliases], key=lambda alias: -len(tokens(alias)))
    for alias in ordered:
        phrase = tuple(phonetic(mass_unit(singular(word))) for word in tokens(alias))
        if contains(words, phrase) or (len(phrase) > 1 and "".join(phrase) in words):
            return alias
    return None
