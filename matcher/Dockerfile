FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY matcher ./matcher

ENV PATH="/app/.venv/bin:$PATH"

CMD ["python", "-u", "matcher/run.py"]
