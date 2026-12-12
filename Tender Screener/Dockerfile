# Tender Screener: picks "Tenders for you" from the scraped tenders.
# Standard library only: no pip install needed.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BACKEND_URL=http://backend:8080 \
    STATE_DIR=/var/lib/screener

WORKDIR /app
COPY screener ./screener

RUN useradd --system --home /var/lib/screener screener \
    && mkdir -p /var/lib/screener && chown screener /var/lib/screener
USER screener

CMD ["python", "-m", "screener.run"]
