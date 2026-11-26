FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_ROOT_USER_ACTION=ignore

# tini gives clean signal handling so `docker compose stop` shuts the bot down gracefully
RUN apt-get update && apt-get install -y --no-install-recommends tini ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Run as a non-root user (the Claude CLI also expects a normal home directory)
RUN useradd --create-home --uid 1000 pa
WORKDIR /app

# Install dependencies in their own layer so code changes don't reinstall them.
# A stub package lets pip resolve the dependency list from pyproject.toml alone.
COPY pyproject.toml README.md ./
RUN mkdir -p src/pa_agent && touch src/pa_agent/__init__.py \
    && pip install . && pip uninstall -y teams-pa-agent \
    && rm -rf build src   # stale build/ would shadow the real source (COPY keeps old mtimes)

# ---- test: dependencies + dev tools; the source is mounted at /app (see the "test" compose profile)
FROM base AS test
RUN mkdir -p src/pa_agent && touch src/pa_agent/__init__.py \
    && pip install ".[dev]" && pip uninstall -y teams-pa-agent && rm -rf build src
CMD ["python", "-m", "pytest", "-q"]

# ---- runtime (default target)
FROM base AS runtime
COPY src ./src
RUN pip install --no-deps . && rm -rf build \
    && python -c "import pa_agent.app, pa_agent; print('pa_agent', pa_agent.__version__)"

RUN mkdir -p /data && chown pa:pa /data
USER pa

ENV DATABASE_URL=sqlite:////data/pa_agent.db \
    HOME=/home/pa

EXPOSE 3978
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "pa_agent"]
