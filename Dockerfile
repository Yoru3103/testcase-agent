FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY pyproject.toml README.md constraints.txt ./
COPY src/ ./src/
COPY config/review/ ./config/review/

RUN python -m pip install --no-cache-dir --constraint constraints.txt . \
    && useradd --create-home --user-group --uid 10001 agent \
    && mkdir -p /app/output \
    && chown agent:agent /app/output

USER agent

ENTRYPOINT ["testcase-agent"]
CMD ["--help"]
