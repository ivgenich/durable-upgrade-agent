from service.settings import settings


def test_prefixed_values_keep_their_case():
    assert settings({"SHOP_NAME": "Corner Shop", "SHOPX": "no"}) == {"name": "Corner Shop"}
