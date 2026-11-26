FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# tini gives clean signal handling so `docker compose stop` shuts the bot down gracefully
RUN apt-get update && apt-get install -y --no-install-recommends tini ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Run as a non-root user (the Claude CLI also expects a normal home directory)
RUN useradd --create-home --uid 1000 pa
WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

RUN mkdir -p /data && chown pa:pa /data
USER pa

ENV DATABASE_URL=sqlite:////data/pa_agent.db \
    HOME=/home/pa

EXPOSE 3978
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "pa_agent"]
