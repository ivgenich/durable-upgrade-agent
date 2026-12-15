class HTTPError(Exception):
    def __init__(self, status: int, url: str) -> None:
        super().__init__(f"{status} {url}")
        self.status = status
        self.url = url


class HTTPNotFound(HTTPError):
    pass
