# TASK-09 · Bàn giao cho Claude

- `src/crawler/core/engine.py` và `verdict.py` giữ `NO_NEW_JOBS` ở
  `INCOMPLETE`. Mẫu sạch qua verify. Đã thêm comment cho `Engine.__init__`.
- `configs/sources/vietnamworks.yaml` còn 111 trường. Đã đồng bộ bốn body
  POST trong `tests/fixtures/vietnamworks/index.json`. Dữ liệu mẫu giữ nguyên.
- Cập nhật `tests/unit/test_engine.py`, `test_verdict.py`,
  `test_vietnamworks_adapter.py`, `README.md` và `docs/WORKLOG.md`.

`python -m pytest -q` đạt 429 test và 23 subtest. Một test bỏ qua vì thiếu Airflow.
