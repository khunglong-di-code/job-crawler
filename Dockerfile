FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.lock.txt .
RUN python -m pip install --no-cache-dir -r requirements.lock.txt

COPY pyproject.toml README.md ./
COPY src/ ./src/
COPY configs/ ./configs/

RUN python -m pip install --no-cache-dir --no-deps .

RUN mkdir -p /app/var/state

CMD ["python", "-c", "import crawler; print('Crawler environment ready')"]