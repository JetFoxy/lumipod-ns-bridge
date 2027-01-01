FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Europe/Moscow \
    PYTHONPATH=/app/src

RUN pip install --no-cache-dir requests pycryptodome

WORKDIR /app

COPY pyproject.toml ./
COPY src ./src

CMD ["python", "-m", "lumipod2ns.main"]
