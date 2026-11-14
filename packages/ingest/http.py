"""Wspólny klient HTTP (httpx) z przyjaznym User-Agentem."""

from __future__ import annotations

import os

import httpx

DEFAULT_TIMEOUT = 20.0


def user_agent() -> str:
    return os.environ.get(
        "HTTP_USER_AGENT",
        "OtwarteFirmy/0.1 (open-source Polish company register)",
    )


def client(timeout: float = DEFAULT_TIMEOUT) -> httpx.Client:
    return httpx.Client(
        timeout=timeout,
        headers={"User-Agent": user_agent(), "Accept": "application/json"},
        follow_redirects=True,
    )
