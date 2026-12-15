from service.settings import settings


def test_only_prefixed_names_are_read():
    assert settings({"SHOP_PORT": "8080", "HOME": "/root"}) == {"port": "8080"}
