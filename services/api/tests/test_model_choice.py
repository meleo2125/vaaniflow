"""D-99: the model identifies the product, the engine verifies instead of vetoing. Extra words the
catalog does not know ("chahiye", "Tata") no longer make a clear product "not found", and an id
the model sends is accepted when the rep's own words, run through the matcher, point at it."""

import pytest

from tests.test_area import make
from tests.test_slate import Rep


def rep() -> Rep:
    engine, _ = make()
    return Rep(engine)


def lines(result) -> list[tuple[str | None, int | None]]:
    return [(line.sku_id, line.qty) for line in result.data.lines]


# ---- the matcher: words nothing in the catalog knows are set aside, and the answer asks ---------


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("20 kilo atta chahiye", "SKU-ATTA-20"),
        ("atta 20 kilo chahiye", "SKU-ATTA-20"),
        ("mujhe 20 kilo atta", "SKU-ATTA-20"),
        ("20 kilo atta bhaiya", "SKU-ATTA-20"),
        ("20 kilo atta please", "SKU-ATTA-20"),
        ("ek 20 kilo atta", "SKU-ATTA-20"),
        ("Aashirvaad atta 5 kg", "SKU-ATTA-5"),
        ("pure atta 10 kg", "SKU-ATTA-10"),
        ("Tata salt 1 kg", "SKU-SALT-1"),
        ("Tata tea 250 g", "SKU-TEA-250"),
        ("basmati rice 25 kg", "SKU-RICE-25"),
        ("Rajdhani dal 5 kg", "SKU-DAL-5"),
    ],
)
def test_words_the_catalog_does_not_know_make_the_agent_ask_not_give_up(
    query: str, expected: str
) -> None:
    engine, _ = make()
    result = engine.find_sku(query)
    assert result.ok and result.code == "AMBIGUOUS", (query, result)
    assert [row.sku_id for row in result.data.matches] == [expected]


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
        "Tata atta 10 kg aur dal",
    ],
)
def test_a_known_other_product_in_the_query_still_blocks_the_match(query: str) -> None:
    engine, _ = make()
    result = engine.find_sku(query)
    assert result.code != "OK", (query, result)


# ---- the order path: the model's id with the words the rep said ---------------------------------


def test_the_model_id_is_accepted_when_the_rep_words_point_at_it() -> None:
    r = rep()
    result = r.says(
        "Sharma ji SV Road 20 kilo atta chahiye 2 bag",
        {
            "customer": {"query": "Sharma ji SV Road"},
            "items": [
                {
                    "sku": {"id": "SKU-ATTA-20", "heard": "20 kilo atta chahiye"},
                    "qty": 2,
                    "unit": "bag",
                }
            ],
        },
    )
    assert result.ok and not result.data.ambiguous, result
    assert lines(result) == [("SKU-ATTA-20", 2)]


def test_a_brand_word_the_catalog_lacks_is_asked_about_not_accepted() -> None:
    """The engine cannot tell "Tata" (a brand) from "mustard" (another product): it asks."""
    r = rep()
    result = r.says(
        "Sharma ji SV Road Tata salt 1 kg 3 bag",
        {
            "customer": {"query": "Sharma ji SV Road"},
            "items": [
                {"sku": {"id": "SKU-SALT-1", "heard": "Tata salt 1 kg"}, "qty": 3, "unit": "bag"}
            ],
        },
    )
    assert lines(result)[0][0] is None
    assert result.data.ambiguous and result.data.ambiguous[0].options == ["Salt 1 kg (25 pack bag)"]


def test_an_id_the_words_do_not_point_at_is_not_accepted() -> None:
    r = rep()
    result = r.says(
        "Sharma ji SV Road 20 kilo atta chahiye 2 bag",
        {
            "customer": {"query": "Sharma ji SV Road"},
            "items": [
                {
                    "sku": {"id": "SKU-ATTA-5", "heard": "20 kilo atta chahiye"},
                    "qty": 2,
                    "unit": "bag",
                }
            ],
        },
    )
    assert ("SKU-ATTA-5", 2) not in lines(result)


def test_an_id_the_rep_never_decided_between_sizes_is_not_accepted() -> None:
    """ "atta" fits three sizes: the model may not pick one for the rep."""
    r = rep()
    result = r.says(
        "Sharma ji SV Road 2 bag atta",
        {
            "customer": {"query": "Sharma ji SV Road"},
            "items": [{"sku": {"id": "SKU-ATTA-20", "heard": "atta"}, "qty": 2, "unit": "bag"}],
        },
    )
    assert lines(result)[0][0] is None
    assert result.data.ambiguous and set(result.data.ambiguous[0].options) >= {
        "Atta 10 kg bag",
        "Atta 20 kg bag",
        "Atta 5 kg bag",
    }


def test_heard_words_nobody_said_are_still_rejected() -> None:
    r = rep()
    result = r.says(
        "Sharma ji SV Road 2 bag atta",
        {
            "customer": {"query": "Sharma ji SV Road"},
            "items": [
                {"sku": {"id": "SKU-ATTA-20", "heard": "20 kilo atta"}, "qty": 2, "unit": "bag"}
            ],
        },
    )
    assert ("SKU-ATTA-20", 2) not in lines(result)


def test_a_retailer_id_with_a_shop_word_the_retailer_lacks_is_still_asked_about() -> None:
    """Products are accepted on the model's say-so when the words clearly point at them; a retailer
    named "Gupta Traders" may not be in the catalog at all, so the rep is asked."""
    r = rep()
    result = r.says(
        "Gupta Traders 5 bag 10 kilo atta",
        {
            "customer": {"id": "C-003", "heard": "Gupta Traders"},
            "items": [{"sku": {"query": "10 kilo atta"}, "qty": 5, "unit": "bag"}],
        },
    )
    assert result.data.customer is None or result.data.customer.customer_id != "C-003"
    assert result.data.ambiguous


def order_with(heard: str, sku_id: str, transcript: str | None = None):
    r = rep()
    unit = "bag" if sku_id.startswith(("SKU-ATTA", "SKU-RICE", "SKU-DAL", "SKU-SALT")) else "case"
    return r.says(
        f"Sharma ji SV Road {transcript or heard} 2 {unit}",
        {
            "customer": {"query": "Sharma ji SV Road"},
            "items": [{"sku": {"id": sku_id, "heard": heard}, "qty": 2, "unit": unit}],
        },
    )


@pytest.mark.parametrize(
    ("sku_id", "heard"),
    [
        ("SKU-OIL-1", "mustard oil"),
        ("SKU-OIL-1", "sarson tel"),
        ("SKU-OIL-1", "olive oil"),
        ("SKU-OIL-1", "Fortune sunflower oil"),
        ("SKU-MAGGI-12", "Yippee noodles"),
        ("SKU-SOAP-4", "Dettol soap"),
        ("SKU-SOAP-4", "soap powder"),
        ("SKU-PARLEG-12", "Britannia parle"),
        ("SKU-DAL-5", "chana dal"),
        ("SKU-DAL-5", "moong dal"),
    ],
)
def test_a_word_that_names_another_product_is_never_accepted_with_the_model_id(
    sku_id: str, heard: str
) -> None:
    result = order_with(heard, sku_id)
    assert lines(result)[0][0] is None, (heard, result)


@pytest.mark.parametrize(
    ("sku_id", "heard"),
    [
        ("SKU-DAL-5", "dal tea"),
        ("SKU-DAL-5", "dal noodles"),
        ("SKU-DAL-5", "dal salt"),
        ("SKU-TEA-250", "chai salt"),
        ("SKU-PARLEG-12", "parle oil"),
        ("SKU-DAL-5", "maggi dal"),
        ("SKU-ATTA-10", "atta 10 kg aur dhal"),
        ("SKU-ATTA-10", "atta 10 kg aur chawl"),
    ],
)
def test_two_products_in_one_heard_text_are_never_accepted_as_one(sku_id: str, heard: str) -> None:
    result = order_with(heard, sku_id)
    assert lines(result)[0][0] is None, (heard, result)


@pytest.mark.parametrize(
    ("sku_id", "heard"),
    [
        ("SKU-ATTA-20", "20 kilo atta chahiye"),
        ("SKU-ATTA-20", "mujhe 20 kilo atta"),
        ("SKU-ATTA-20", "20 kilo atta please"),
        ("SKU-ATTA-20", "20 kilo atta bhaiya"),
        ("SKU-ATTA-10", "atta 10 kg chahiye"),
        ("SKU-TEA-250", "250 g chai chahiye"),
        ("SKU-OIL-1", "1 L chahiye"),
    ],
)
def test_filler_words_alone_do_not_stop_the_model_id_standing(sku_id: str, heard: str) -> None:
    result = order_with(heard, sku_id)
    assert lines(result) == [(sku_id, 2)], (heard, result)
    assert not result.data.ambiguous
