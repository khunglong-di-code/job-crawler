"""Key naming for the landing zone, in one place."""

from datetime import datetime


# Raw response body of one request.
def raw_key(source: str, when: datetime, run_id: str, req_key: str) -> str:
    return f"raw/{source}/{when:%Y-%m-%d}/{run_id}/{req_key}.html"


# Extracted data (raw job payloads) of one request, as JSON.
def extracted_key(source: str, when: datetime, run_id: str, req_key: str) -> str:
    return f"extracted/{source}/{when:%Y-%m-%d}/{run_id}/{req_key}.json"


# Manifest describing everything written by one run.
def manifest_key(source: str, when: datetime, run_id: str) -> str:
    return f"manifests/{source}/{when:%Y-%m-%d}/{run_id}.json"
