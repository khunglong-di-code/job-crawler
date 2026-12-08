# Crawler Platform

A modular multi-source web crawler for Data Lakehouse ingestion.

## Architecture

- Modular Monolith
- Adapter Pattern
- Persistent URL Frontier
- Single-host Deployment

## Technology Stack

- Python 3.12
- Requests
- BeautifulSoup & lxml
- SQLite
- MinIO
- Apache Airflow
- Docker & Docker Compose
- pytest

## Development Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock.txt
python -m pip install -e ".[dev]"
cp .env.example .env
```

## Testing

```bash
python -m pytest -v
```

## Project Roadmap

- [x] Phase 1 - Project Initialization
- [ ] Phase 2 - Docker & Docker Compose
- [ ] Phase 3 - MinIO Setup
- [ ] Phase 4 - Apache Airflow Setup
- [ ] Phase 5 - Infrastructure Integration
- [ ] Phase 6 - Crawler Implementation

## Current Scope

- Initial source: ITviec
- Offline fixture development
- Live crawling disabled

- [x] Phase 1 - Project Initialization
- [x] Phase 2 - Docker & Docker Compose
- [ ] Phase 3 - MinIO Setup
- [ ] Phase 4 - Apache Airflow Setup
- [ ] Phase 5 - Infrastructure Integration
- [ ] Phase 6 - Crawler Implementation