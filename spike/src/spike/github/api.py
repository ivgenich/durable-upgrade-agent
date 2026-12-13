"""Minimal GitHub GraphQL + REST client. Returns raw JSON and status so responses can become fixtures."""

from dataclasses import dataclass
from typing import Any

import httpx

API = "https://api.github.com"


@dataclass
class GitHub:
    token: str

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=API, timeout=30, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })

    def graphql(self, query: str, variables: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self._client() as c:
            r = c.post("/graphql", json={"query": query, "variables": variables})
            return r.status_code, r.json()

    def get(self, path: str, **params: Any) -> tuple[int, Any]:
        with self._client() as c:
            r = c.get(path, params=params)
            return r.status_code, r.json()

    def post(self, path: str, body: dict[str, Any]) -> tuple[int, Any]:
        with self._client() as c:
            r = c.post(path, json=body)
            return r.status_code, r.json()

    def delete(self, path: str) -> int:
        with self._client() as c:
            return c.delete(path).status_code
