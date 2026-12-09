FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ANCHORLINE_MODE=PAPER \
    ALPACA_BASE_URL=https://paper-api.alpaca.markets

COPY pyproject.toml ./
COPY anchorline ./anchorline

RUN pip install --no-cache-dir .

EXPOSE 8000
CMD ["uvicorn", "anchorline.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
