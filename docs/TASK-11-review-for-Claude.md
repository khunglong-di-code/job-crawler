# TASK-11 · Bàn giao (Claude thực hiện thay Codex)

Codex hết token nên Claude làm trực tiếp theo `TASK-11-ops-followups.md`.

- `enabled: false` có hiệu lực: `cli.py` (thoát mã 2), `agent/__main__.py`
  (từ chối nạp), `scripts/run_agent_windows.ps1` (bỏ qua profile tắt),
  `dags/crawl_itviec_daily.py` (không tạo DAG cho nguồn tắt).
- `configs/live/vietnamworks.yaml` đặt `enabled: false` (HTTP 403 ngày 19/12/2026).
- `check_agent` báo rõ khi agent cũ không có `sources`.
- README mục 3d và `docs/SYSTEM_DESIGN.md` đã cập nhật.
- `python -m pytest -q`: 442 passed, 1 skipped.

Việc của người vận hành: dừng agent ở 8765 và 8766, chạy
`run_agent_windows.ps1`, kiểm tra health có `itviec`, `joboko`, `saramin`,
chạy một lần từng DAG qua scheduler rồi bỏ tạm dừng; đặt `FERNET_KEY`.
