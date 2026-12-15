from blog.urls import post_url


def test_post_url_is_under_posts():
    url = post_url("Hello World")
    assert url.startswith("/posts/hello")
