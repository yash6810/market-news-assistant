FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FEED_API_KEY=demo-key \
    LLM_PROVIDER=none

WORKDIR /app

# Lean dependency install (FastAPI, uvicorn, pydantic, httpx, pytest, python-dotenv).
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Application code + the provided (unmodified) news feed.
COPY app ./app
COPY feed ./feed

# App on 8000; feed on 9000 (run as a separate compose service below).
EXPOSE 8000 9000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
