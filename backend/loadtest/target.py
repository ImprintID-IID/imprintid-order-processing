"""The real API and worker, with every outside call turned towards the simulated services.

uvicorn loadtest.target:app   or   python -m loadtest.target
"""

import httpx

from app.core.config import get_settings
from app.integrations import http
from app.main import app

SERVICES = "http://127.0.0.1:8899"


class _Local(httpx.BaseTransport):
    """Nothing can leave this computer: the host becomes a part of a local address."""

    def __init__(self) -> None:
        self._inner = httpx.HTTPTransport(limits=httpx.Limits(max_connections=60))

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = httpx.URL(f"{SERVICES}/{request.url.host}{request.url.raw_path.decode()}")
        request.headers["host"] = "127.0.0.1:8899"
        return self._inner.handle_request(
            httpx.Request(request.method, url, headers=request.headers, stream=request.stream)  # type: ignore[arg-type]
        )


assert "load" in get_settings().database_url.get_secret_value().rsplit("/", 1)[-1], (
    "Use a database named for load tests"
)
http.transport = _Local()

__all__ = ["app"]

if __name__ == "__main__":
    from app import worker

    worker.main()
