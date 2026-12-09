# The stand-in of the Jubilee API (STAND-IN, not Harmony), and nothing else:
# no MCP server, no client, no credentials. Fake data only.

# 1. Build stage: install only the stand-in's dependencies, exactly as pinned in uv.lock.
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.14 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --only-group standin --no-install-project

# 2. Runtime stage: the virtual environment and the stand-in code, run as a non-root user.
FROM python:3.12-slim
RUN useradd --create-home --uid 10001 standin
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY standin/ standin/
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER standin
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
CMD ["uvicorn", "standin.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
