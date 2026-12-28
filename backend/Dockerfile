FROM python:3.15-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_COMPILE_BYTECODE=1 PATH=/srv/.venv/bin:$PATH
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY alembic.ini ./
COPY migrations migrations
COPY app app
RUN useradd --system --uid 10001 iop && mkdir -p var/documents && chown -R iop var
USER iop
EXPOSE 8000
# The worker uses the same image with: python -m app.worker
# FORWARDED_ALLOW_IPS must name the proxy, so clients can't fake their address.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers", "--timeout-keep-alive", "75"]
