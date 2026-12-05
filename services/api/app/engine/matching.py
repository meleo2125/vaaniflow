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
        parts.extend(re.findall(r"\d+|\D+", word) if any(c.isdigit() for c in word) else [word])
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


def _loose(word: str) -> str:
    """A spelling that keeps vowels (so tea, to, atta stay apart; dal, dil too) and only folds
    doubled letters and scripts: atta, aata and आटा meet."""
    return re.sub(r"(.)\1+", r"\1", phonetic(word, collapse_vowels=False))


_MEASURE_NAMES = {
    "g": {"gm", "gms", "gram", "grams", "ग्राम"},
    "l": {"ltr", "litre", "liter", "litres", "liters", "लीटर"},
    "ml": {"millilitre", "milliliter", "millilitres", "milliliters", "मिलीलीटर"},
}
_MEASURES = {"kg", "g", "l", "ml"}


def measure_unit(word: str) -> str:
    """kg, g, l and ml under every spelling people use: "kilo", "gram", "litre", "लीटर"."""
    word = mass_unit(word)
    return next((unit for unit, names in _MEASURE_NAMES.items() if word in names), word)


def _forms(
    pack: ActionPack, words: tuple[str, ...], *, customer: bool, loose: bool = False
) -> tuple[str, ...]:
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
    fold = _loose if loose else phonetic
    return tuple(
        fold(measure_unit(canonical.get(word, canonical.get(singular(word), singular(word)))))
        for word in words
    )


def _lexicon_words(pack: ActionPack, group: str, key: str) -> tuple[str, ...]:
    rows = pack.lexicon.get(group, {}).get(key, [])
    return (
        tuple(word for phrase in rows for word in tokens(str(phrase)))
        if isinstance(rows, list)
        else ()
    )


def _generic_forms(pack: ActionPack, *, customer: bool) -> tuple[set[str], set[str]]:
    """Words that never identify anything on their own, in the spelling the ranking compares.
    `ignored` words add nothing and cost nothing (honorifics, "wale", "ke yahan", counts and units).
    `shop` words ("store", "mart") are part of names, so they never carry a match alone, but one
    the retailer does not have is a doubt worth a question."""
    loose = not customer
    if customer:
        raw = (
            *_lexicon_words(pack, "customers", "honorifics"),
            *linking_words(pack),
            *_lexicon_words(pack, "customers", "filler"),
        )
        shop = _lexicon_words(pack, "customers", "shop_words")
    else:
        units = pack.lexicon.get("units", {})
        raw = (
            *linking_words(pack),
            *_lexicon_words(pack, "skus", "packaging"),
            *units,
            *(word for aliases in units.values() if isinstance(aliases, list) for word in aliases),
            *_MEASURES,
        )
        shop = ()
    return (
        set(_forms(pack, tuple(raw), customer=customer, loose=loose)),
        set(_forms(pack, tuple(shop), customer=customer, loose=loose)),
    )


def _catalog_forms(pack: ActionPack, records: list[Record]) -> set[str]:
    """Every word any product's name or alias uses, in the vowel-keeping spelling."""
    return {
        word
        for record in records
        for alias in [record["name"], *record["aliases"]]  # type: ignore[union-attr]
        for word in _forms(pack, split_size(tokens(alias)), customer=False, loose=True)
    }


def unknown_words(pack: ActionPack, records: list[Record], query: str) -> list[str]:
    """The words of a product query that nothing in the catalog uses and that are not a count,
    a unit or a joining word ("chahiye", "Tata", "mustard"): said words, as the rep said them."""
    words = split_size(tokens(query))
    forms = _forms(pack, words, customer=False, loose=True)
    ignored, _ = _generic_forms(pack, customer=False)
    known = _catalog_forms(pack, records)
    return [
        word
        for word, form in zip(words, forms, strict=True)
        if form not in known and form not in ignored and not form.isdigit()
    ]


def filler_words(pack: ActionPack) -> set[str]:
    """Words that only make a request polite ("chahiye", "please"); see `lexicon.skus.filler`."""
    return set(_lexicon_words(pack, "skus", "filler"))


def _rank(
    pack: ActionPack,
    records: list[Record],
    query: tuple[str, ...],
    *,
    customer: bool,
    route: int | None,
    id_field: str,
    sizes: Collection[tuple[str, str]] = (),
) -> list[Match]:
    if not query:
        return []
    # With a size said, compare words by their vowel-keeping spelling: tea and atta must not meet.
    query_form = _forms(pack, query, customer=customer, loose=not customer)
    ignored, shop = _generic_forms(pack, customer=customer)
    joined_forms = {
        phonetic(word)
        for word in (pack.lexicon.get("customers", {}).get("honorifics", []) if customer else [])
    }
    # The words that say who or what this is: not numbers, units, honorifics, filler or shop words.
    core = [word for word in query_form if word not in ignored | shop and not word.isdigit()]
    anchors = set(core)
    if not core and not sizes:
        return []  # only counts, units, honorifics, filler or shop words: nothing says who or what
    # Extra words the direct matching cannot absorb. An honorific alone ("Sharma ji") is not one:
    # the aliases already carry it, and treating it as filler would blur Sharma ji from Sharma.
    extra = [
        word
        for word in query_form
        if (word in ignored or word in shop or (word.isdigit() and not customer))
        and word not in joined_forms
    ]
    cutoff = pack.matching.fuzzy_score_cutoff if pack.matching else 0.0
    unknown: list[str] = []
    if not customer:
        # Words nothing in the catalog knows ("chahiye", "Tata") are set aside for products: they
        # are filler or a brand, not another product. A word the catalog knows but this product
        # does not own (the "dal" in "atta 10 kg aur dal") still blocks the match.
        known = _catalog_forms(pack, records)
        unknown = [word for word in core if word not in known]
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
        vocabulary = {
            word
            for words in spoken
            for word in _forms(pack, words, customer=customer, loose=not customer)
        }
        words_ok = set(core) <= vocabulary  # every distinctive word said is this record's own
        # With unknown words set aside, the rest must be this record's own, but only to ask.
        soft_ok = bool(unknown) and {w for w in core if w not in unknown} <= vocabulary
        sure = COVERED_NAME if words_ok else COVERED_NAME - 0.1
        if sizes and not sizes <= {pair for words in spoken for pair in _size_pairs(words)}:
            continue  # a size was said: only a product sold in that size (number AND unit)
        for words in spoken:
            form = _forms(pack, words, customer=customer, loose=not customer)
            joined_honorific = (
                len(form) > 1 and form[-1] in joined_forms and query_form == ("".join(form),)
            )
            full = query_form == form or joined_honorific
            partial = len(query) == 1 and query_form[0] in form and query_form[0] in anchors
            if full or partial:
                # Score the matched span so a shared surname or size-less product stays ambiguous.
                matched = form if full and not joined_honorific else (query_form[0],)
                score = max(score, fuzz.ratio(" ".join(query_form), " ".join(matched)) / 100)
                exact = exact or query == words
            elif contains(form, query_form) or (
                not sizes and len(query_form) == len(form) and not anchors.isdisjoint(form)
            ):  # the same-length typo rule is off with a size: one wrong word must not pass
                score = max(score, fuzz.ratio(" ".join(query_form), " ".join(form)) / 100)
            if sizes and (words_ok or soft_ok) and len(form) > 1 and set(form) <= set(query_form):
                # Everything the product is called was said, in any order, with filler words
                # between ("aata 20 kilo ka bag"): as sure as the exact name.
                score = max(score, sure)
            if customer:
                meaningful = [word for word in form if word not in ignored]
                if words_ok and len(meaningful) > 1 and set(meaningful) <= set(query_form):
                    # "Gupta Provision store wale": the whole name was said, with extra words.
                    score = max(score, COVERED_NAME)
        if sizes and len(query_form) > 1:
            # "20kg bag", "25 kg chawal": every word said is one of this product's own words.
            joining = {_loose(word) for word in linking_words(pack)}
            said = {word for word in query_form if word not in joining and word not in unknown}
            if said <= vocabulary and (words_ok or soft_ok):
                score = max(score, sure)
        known_core = [word for word in core if word not in unknown]
        if (
            known_core
            and set(known_core) <= vocabulary
            and (sizes or len(query_form) > 1)
            and (extra or unknown)
        ):
            # Every distinctive word said is one of this record's own words; the rest is a
            # count, a unit, "ke yahan" or a shop word. A shop word the record lacks is a doubt.
            # A shop word or honorific the record lacks ("Sharma ji" vs Sharma Kirana) is a doubt.
            strays = [
                word
                for word in query_form
                if (word in shop or word in joined_forms) and word not in vocabulary
            ]
            score = max(score, COVERED_NAME - (0.1 if strays or not words_ok else 0.0))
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


def _size_pairs(words: tuple[str, ...]) -> set[tuple[str, str]]:
    """The sizes in some words as (number, unit): "20 kilo" -> ("20", "kg"), "1 L" -> ("1", "l").
    The 12 in "12 pouch case" is a pack count, not a size, because no measure follows it."""
    return {
        (word, measure_unit(words[index + 1]))
        for index, word in enumerate(words[:-1])
        if word.isdigit() and measure_unit(words[index + 1]) in _MEASURES
    }


def _asked_sizes(query: tuple[str, ...]) -> set[tuple[str, str]]:
    """The sizes a product query names: a number right before kg, g, L or ml ("20 kg bag"). A bare
    number ("10 atta") is a count and is left to the ordinary ranking, which asks."""
    return _size_pairs(query)


def rank_skus(
    pack: ActionPack,
    records: list[Record],
    query: str,
    *,
    id_field: str = "sku_id",
) -> list[Match]:
    if re.search(r"\d[.,]\d", query):
        return []  # no product is sold in a decimal size ("1.5 kg"); never round it to another
    words = split_size(tokens(query))
    matches = _rank(
        pack,
        records,
        words,
        customer=False,
        route=None,
        id_field=id_field,
        sizes=_asked_sizes(words),
    )
    # A kind the catalog does not stock ("chana dal", "soya oil") must not fall back to the one
    # it does ("dal", "oil"): a product is kept only if its own names include each kind asked.
    kinds = {_loose(singular(word)) for word in _lexicon_words(pack, "skus", "variants")}
    asked = {_loose(singular(word)) for word in words} & kinds
    if not asked:
        return matches
    return [match for match in matches if asked <= _own_words(match.record)]


def _own_words(record: Record) -> set[str]:
    names = [str(record.get("name", "")), *map(str, record.get("aliases") or [])]
    return {_loose(singular(word)) for name in names for word in tokens(name)}


def spoken_alias(transcript: str, name: str, aliases: list[str]) -> str | None:
    words = tuple(phonetic(mass_unit(singular(word))) for word in tokens(transcript))
    ordered = sorted([name, *aliases], key=lambda alias: -len(tokens(alias)))
    for alias in ordered:
        phrase = tuple(phonetic(mass_unit(singular(word))) for word in tokens(alias))
        if contains(words, phrase) or (len(phrase) > 1 and "".join(phrase) in words):
            return alias
    return None
