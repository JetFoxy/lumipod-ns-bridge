FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Europe/Moscow \
    PYTHONPATH=/app/src \
    LUMIPOD2NS_STATE_PATH=/data/state.json

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 lumipod \
    && useradd --uid 1000 --gid lumipod --no-create-home --shell /usr/sbin/nologin lumipod \
    && install -d -o lumipod -g lumipod /data
RUN pip install --no-cache-dir requests pycryptodome

WORKDIR /app

COPY pyproject.toml ./
COPY src ./src

USER lumipod

CMD ["python", "-m", "lumipod2ns.main"]
