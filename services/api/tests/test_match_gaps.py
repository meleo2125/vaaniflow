"""Natural phrasings the matcher used to fumble: filler around a retailer name, one shared generic
word or number outranking the real name, and units other than kg (D-98)."""

import pytest

from app.engine.confidence import SpeechEvidence
from tests.test_area import make

C = {
    "sharma": "C-001",
    "kirana": "C-002",
    "gupta": "C-003",
    "verma": "C-004",
    "khan": "C-005",
    "murugan": "C-006",
    "patel": "C-007",
    "joshi": "C-008",
}


def customer(query: str):
    engine, _ = make()
    return engine.find_customer(query)


def sku(query: str):
    engine, _ = make()
    return engine.find_sku(query)


# ---- retailers: filler and shop words around the name ------------------------------------------


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Verma mart wale", "verma"),
        ("Verma Mart wale", "verma"),
        ("Khan stores ke yahan", "khan"),
        ("Khan bhai ki dukan", "khan"),
        ("Khan bhai ki dukaan", "khan"),
        ("Murugan anna kadai", "murugan"),
        ("Joshi ji ke yahan", "joshi"),
        ("Patel ji ke yahan", "patel"),
        ("provision wale Gupta", "gupta"),
        ("Gupta ji ki dukaan", "gupta"),
        ("Gupta Provision Store", "gupta"),
        ("Gupta Provision store wale", "gupta"),
        ("गुप्ता जी की दुकान", "gupta"),
        ("खान भाई के यहाँ", "khan"),
        ("முருகன் அண்ணா", "murugan"),
        ("முருகன் கடை", "murugan"),
        ("முருகன்", "murugan"),
    ],
)
def test_filler_around_a_retailer_name_is_ignored(query: str, expected: str) -> None:
    result = customer(query)
    assert result.ok and result.code == "OK", (query, result)
    assert result.data.matches[0].customer_id == C[expected]
    assert not result.data.needs_disambiguation


def test_the_area_and_the_full_name_with_a_store_word_pick_the_right_retailer() -> None:
    result = customer("Gupta Provision Store SV Road")
    assert result.code == "OK" and result.data.matches[0].customer_id == C["gupta"]


def test_the_right_retailer_is_never_replaced_by_one_that_shares_only_store() -> None:
    """ "Gupta Provision store" used to offer only Sharma General Store, which shares "store"."""
    result = customer("Gupta Provision store")
    assert [row.customer_id for row in result.data.matches][:1] == [C["gupta"]]
    assert C["sharma"] not in {row.customer_id for row in result.data.matches}


@pytest.mark.parametrize(
    ("query", "wanted", "must_not_offer"),
    [
        ("Joshi Stores", "joshi", {"khan", "murugan"}),
        ("Joshi supermarket", "joshi", {"khan", "murugan"}),
        ("Gupta Traders", "gupta", {"patel"}),
        ("Verma Provision", "verma", {"gupta"}),
        ("Sharma Mart", "sharma", {"verma"}),
    ],
)
def test_a_shared_shop_word_never_puts_another_retailer_first(
    query: str, wanted: str, must_not_offer: set[str]
) -> None:
    result = customer(query)
    ids = [row.customer_id for row in result.data.matches]
    assert ids and ids[0] in {C[wanted], C["kirana"]}, (query, ids)
    assert not {C[name] for name in must_not_offer} & set(ids), (query, ids)


def test_a_shop_word_the_retailer_does_not_have_asks_instead_of_proceeding() -> None:
    result = customer("Gupta Traders")
    assert result.code == "AMBIGUOUS" and result.data.needs_disambiguation


@pytest.mark.parametrize("query", ["Sharma", "Sharma wale", "Sharma ke yahan"])
def test_two_sharmas_still_ask_which_one(query: str) -> None:
    """ "Sharma ji" alone is the alias of Sharma General Store and resolves to it (golden path)."""
    result = customer(query)
    assert result.code == "AMBIGUOUS"
    assert {row.customer_id for row in result.data.matches} == {C["sharma"], C["kirana"]}


@pytest.mark.parametrize("query", ["Stores", "dukaan", "General Store", "Market Yard", "ke yahan"])
def test_only_generic_words_never_pick_a_retailer(query: str) -> None:
    result = customer(query)
    assert result.code != "OK", (query, result)


def test_an_order_names_the_retailer_with_filler_words() -> None:
    engine, _ = make()
    engine.record_user_turn("")
    result = engine.update_order(
        {
            "customer": {"query": "Verma mart wale"},
            "items": [{"sku": {"query": "10 kilo atta"}, "qty": 5, "unit": "bag"}],
        },
        evidence=SpeechEvidence(
            transcript="Verma mart wale 5 bag 10 kilo atta", turn_id="t1", typed=True
        ),
    )
    assert result.ok and not result.data.ambiguous, result
    assert result.data.customer is not None and result.data.customer.name == "Verma Mart"


# ---- products: one shared number or unit must not outrank the name ----------------------------


@pytest.mark.parametrize(
    "query",
    ["Parle-G 10 case", "parle 10 case", "parle ji 5 case", "Parle G 10 peti", "10 case parle"],
)
def test_a_quantity_beside_a_product_name_is_not_a_match_for_another_product(query: str) -> None:
    """ "Parle-G 10 case" used to offer only the 10 kg atta: they share the number 10."""
    result = sku(query)
    assert result.ok and result.code == "OK", (query, result)
    assert [row.sku_id for row in result.data.matches] == ["SKU-PARLEG-12"]


@pytest.mark.parametrize("query", ["10 bag atta", "2 bag atta", "atta 2 bag", "aata 5 bori"])
def test_a_count_beside_atta_still_asks_which_size(query: str) -> None:
    result = sku(query)
    assert result.code == "AMBIGUOUS"
    assert {row.sku_id for row in result.data.matches} == {
        "SKU-ATTA-5",
        "SKU-ATTA-10",
        "SKU-ATTA-20",
    }


def test_chai_patti_with_a_number_is_the_tea() -> None:
    result = sku("chai patti 250")
    assert result.code == "OK" and result.data.matches[0].sku_id == "SKU-TEA-250"


# ---- products: units other than kg ------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("1 litre oil", "SKU-OIL-1"),
        ("1 liter oil", "SKU-OIL-1"),
        ("1 ltr tel", "SKU-OIL-1"),
        ("sunflower oil 1 litre", "SKU-OIL-1"),
        ("tel 1 litre", "SKU-OIL-1"),
        ("तेल 1 लीटर", "SKU-OIL-1"),
        ("250 gram chai", "SKU-TEA-250"),
        ("250 gm tea", "SKU-TEA-250"),
        ("250 grams chai", "SKU-TEA-250"),
        ("chai 250 gram", "SKU-TEA-250"),
        ("चाय 250 ग्राम", "SKU-TEA-250"),
        ("1 L oil", "SKU-OIL-1"),
        ("250g chai", "SKU-TEA-250"),
        ("1 kilo namak", "SKU-SALT-1"),
        ("1 kg salt", "SKU-SALT-1"),
    ],
)
def test_litre_and_gram_are_the_same_units_as_l_and_g(query: str, expected: str) -> None:
    result = sku(query)
    assert result.ok and result.code == "OK", (query, result)
    assert result.data.matches[0].sku_id == expected
    assert len(result.data.matches) == 1 or result.data.matches[1].score < 0.9


def test_a_size_in_another_unit_is_not_swapped_for_a_different_product() -> None:
    for query in ("1 litre atta", "250 gram atta", "1 litre tea"):
        result = sku(query)
        assert result.code != "OK", (query, result)


def test_a_spoken_number_before_litre_is_a_size_in_an_order() -> None:
    engine, _ = make()
    engine.record_user_turn("")
    result = engine.update_order(
        {
            "customer": {"query": "Verma ji"},
            "items": [{"sku": {"query": "ek litre tel"}, "qty": 3, "unit": "case"}],
        },
        evidence=SpeechEvidence(
            transcript="Verma ji ek litre tel 3 case", turn_id="t1", typed=True
        ),
    )
    assert result.ok and not result.data.ambiguous, result
    assert [(line.sku_id, line.qty) for line in result.data.lines] == [("SKU-OIL-1", 3)]


@pytest.mark.parametrize("query", ["Sharma ji ki dukaan", "Sharma ji ke yahan", "Sharma ji wale"])
def test_sharma_ji_with_filler_is_the_same_retailer_as_sharma_ji(query: str) -> None:
    """ "Sharma ji" is the alias of Sharma General Store; "ke yahan" must not undo that."""
    assert customer("Sharma ji").data.matches[0].customer_id == C["sharma"]
    result = customer(query)
    assert result.code == "OK" and result.data.matches[0].customer_id == C["sharma"], result


# ---- review round: extra names, decimals, lone generic words, size units, two products ----------


@pytest.mark.parametrize(
    "query",
    [
        "Mohan Verma Mart",
        "Mohan Gupta Provision",
        "Raju Khan Stores",
        "Raju Joshi Super Market",
        "Joshi Super Market Gupta",
        "Gupta Provision Mohan",
        "Not Gupta Provision",
        "Khan Patel Traders",
        "Patel Verma Mart",
        "Sharma Gupta Provision",
        "Sharma ji Gupta Provision",
    ],
)
def test_a_second_name_in_the_query_is_never_silently_dropped(query: str) -> None:
    """Every distinctive word said must be one of the retailer's own words."""
    result = customer(query)
    assert result.code != "OK", (query, result)


@pytest.mark.parametrize(
    "query",
    [
        "0.5 kg salt",
        "1.5 kg salt",
        "0.5 litre oil",
        "1.5 L oil",
        "2.5 litre oil",
        "2.5 kg rice",
        "2.5 kg dal",
        "1.5 kg tea",
        "1,5 kg salt",
    ],
)
def test_a_decimal_size_never_becomes_a_whole_size_product(query: str) -> None:
    result = sku(query)
    assert result.code != "OK", (query, result)


@pytest.mark.parametrize(
    "query",
    ["litre", "litres", "liter", "ltr", "लीटर", "gram", "gm", "grams", "ग्राम", "L", "pouch", "bag"],
)
def test_a_unit_word_alone_never_picks_a_product(query: str) -> None:
    result = sku(query)
    assert result.code != "OK", (query, result)


@pytest.mark.parametrize(
    "query",
    ["Store", "mart", "traders", "provision", "general", "kirana", "market", "super", "ji", "bhai"],
)
def test_a_shop_word_or_honorific_alone_never_picks_a_retailer(query: str) -> None:
    result = customer(query)
    assert result.code != "OK", (query, result)


@pytest.mark.parametrize(
    "query",
    [
        "12 kg noodles",
        "12 g noodles",
        "4 kg soap",
        "48 g soap",
        "24 kg tea",
        "24 g tea",
        "250 kg tea",
        "250 ml tea",
        "1 L salt",
        "1 g salt",
        "25 g salt",
        "1 kg oil",
        "12 kg oil",
        "12 L oil",
    ],
)
def test_a_size_must_be_one_the_product_is_sold_in_with_that_unit(query: str) -> None:
    """The 12, 24, 25 in "12 pouch case" are pack counts, not sizes in kg, g or L."""
    result = sku(query)
    assert result.code != "OK", (query, result)


def test_a_size_that_only_another_product_has_is_not_offered() -> None:
    result = sku("25 kg bag")
    assert [row.sku_id for row in result.data.matches] == ["SKU-RICE-25"]


@pytest.mark.parametrize(
    "query",
    [
        "atta 10 kg aur dal",
        "atta 10 kg aur tea",
        "atta 10 kg aur oil 1 L",
        "10 kg atta 1 litre oil",
        "atta 5 kg dal 5 kg",
        "5 kg atta aur 5 kg dal",
        "5 kg rice 25 kg",
    ],
)
def test_two_products_in_one_query_never_resolve_to_one_of_them(query: str) -> None:
    result = sku(query)
    assert result.code != "OK", (query, result)


# ---- product names reps use that the catalog lacked (D-101) ------------------------------------


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("maggi", "SKU-MAGGI-12"),
        ("Maggie", "SKU-MAGGI-12"),
        ("मैगी", "SKU-MAGGI-12"),
        ("arhar dal", "SKU-DAL-5"),
        ("tur dal", "SKU-DAL-5"),
        ("tuvar dal", "SKU-DAL-5"),
        ("अरहर दाल", "SKU-DAL-5"),
        ("तुअर दाल", "SKU-DAL-5"),
        ("thuvaram paruppu", "SKU-DAL-5"),
        ("துவரம் பருப்பு", "SKU-DAL-5"),
        ("sunflower oil", "SKU-OIL-1"),
        ("ennai", "SKU-OIL-1"),
        ("எண்ணெய்", "SKU-OIL-1"),
        ("parley", "SKU-PARLEG-12"),
        ("arisi", "SKU-RICE-25"),
        ("அரிசி", "SKU-RICE-25"),
        ("uppu", "SKU-SALT-1"),
        ("உப்பு", "SKU-SALT-1"),
        ("soppu", "SKU-SOAP-4"),
        ("சோப்பு", "SKU-SOAP-4"),
        ("கோதுமை மாவு", "SKU-ATTA-10"),
        ("டீ", "SKU-TEA-250"),
        ("நூடுல்ஸ்", "SKU-MAGGI-12"),
    ],
)
def test_names_reps_use_find_the_product(query: str, expected: str) -> None:
    result = sku(query)
    assert result.ok and result.data.matches[0].sku_id == expected, query


@pytest.mark.parametrize("query", ["chana dal", "moong dal", "urad dal", "soya oil", "mustard oil"])
def test_another_kind_of_dal_or_oil_is_not_the_catalog_one(query: str) -> None:
    assert not sku(query).ok, query
