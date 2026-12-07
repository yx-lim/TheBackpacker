# Route API + data pipeline (same image). Multi-arch.
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends osmium-tool curl make \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY Makefile ./
COPY api ./api
COPY pipeline ./pipeline
COPY config ./config
COPY cities ./cities
COPY tests/golden ./tests/golden

ENV PATH="/app/.venv/bin:$PATH" \
    GH_URL="http://graphhopper:8989" \
    TRUST_PROXY="1"
EXPOSE 8000
CMD ["uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
