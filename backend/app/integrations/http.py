"""Calls to outside services, with one meaning for each kind of failure.

Addresses, keys, documents and answers are never logged.
"""

import re
from functools import lru_cache
from typing import Any

import httpx

# Tests put simulated services here. None means the real network.
transport: httpx.BaseTransport | None = None


class ServiceDown(Exception):
    """Timeout, throttling or server fault. Trying again later may help."""

    def __init__(self, message: str = "", *, retry_after: float | None = None, uncertain: bool = False):
        super().__init__(message)
        self.retry_after = retry_after
        self.uncertain = uncertain  # the service may have done the work before the connection failed


class ServiceRefused(Exception):
    """The service understood the request and said no. Trying again won't help."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


@lru_cache
def _client(_: int) -> httpx.Client:
    # Redirects aren't followed, so a key can't be sent on to another host.
    return httpx.Client(transport=transport, follow_redirects=False, limits=httpx.Limits(max_connections=40))


def _wait(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after", "")
    return min(float(value), 3600) if re.fullmatch(r"\d+(\.\d+)?", value) else None


def send(service: str, method: str, url: str, *, timeout: float = 30, **options: Any) -> httpx.Response:
    try:
        response = _client(id(transport)).request(method, url, timeout=httpx.Timeout(timeout, connect=10), **options)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
        raise ServiceDown(f"{service} can’t be reached.") from exc
    except httpx.TransportError as exc:
        raise ServiceDown(f"{service} didn’t answer in time.", uncertain=True) from exc
    if response.status_code == 429:
        raise ServiceDown(f"{service} is busy.", retry_after=_wait(response))
    if response.status_code == 408 or response.status_code >= 500:
        raise ServiceDown(f"{service} has a problem.", retry_after=_wait(response), uncertain=True)
    if response.status_code >= 300:
        try:
            error = response.json().get("error") or {}
        except (ValueError, AttributeError):
            error = {}
        error = error if isinstance(error, dict) else {}
        message = str(error.get("message") or f"{service} refused the request.")
        raise ServiceRefused(response.status_code, str(error.get("code") or ""), message)
    return response
