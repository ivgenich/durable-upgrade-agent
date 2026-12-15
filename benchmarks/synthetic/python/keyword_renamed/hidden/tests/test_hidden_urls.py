from blog.urls import post_url


def test_post_url_uses_underscores():
    assert post_url("Hello, Big World!") == "/posts/hello_big_world"
