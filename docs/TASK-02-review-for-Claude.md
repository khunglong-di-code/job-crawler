# TASK-02 · Báo cáo thử nghiệm cho Claude

**Kết luận** — Luồng Airflow → Windows Fetch Agent → ITviec → MinIO đã lấy
được 20 tin. Airflow ghi nhận DAG `failed` vì crawler dừng ở giới hạn một trang
và trả mã 1. Chưa xác nhận vận hành theo lịch qua Celery worker chính.

## Bằng chứng từ lần chạy live ngày 18/12/2026 UTC

- DAG `crawl_itviec_daily`, run `manual__2026-12-18T22:40:13.490720+00:00`.
- Crawler run `itviec-20261218T224019Z-c9002e`.
- MinIO manifest
  `manifests/itviec/2026-12-18/itviec-20261218T224019Z-c9002e.json`.
- Airflow Postgres ghi `check_agent = success`, `crawl_itviec = failed`.
- Manifest ghi `INCOMPLETE / MAX_PAGES`, 21 request, 1 listing, 20 tin,
  0 lỗi. SQLite tại `var/state/crawler.db` ghi 21 request `done`.
- Đã xác nhận trên MinIO đủ 21/21 object raw và 20/20 object extracted.
  Đã đọc 20 file JSON, tổng cộng 20 bản ghi. Chưa kiểm định từng trường.

## Cách chạy và giới hạn của phép thử

PowerShell khởi động agent từ `D:\progamming\crawler-platform` bằng Python
Windows trong `.venv-win`, profile `configs/live/itviec.yaml`, bind loopback
cổng 8765. Worker Docker gọi được `http://host.docker.internal:8765/health`.
Dùng token tạm trong bộ nhớ. Không sửa file môi trường hay code để chạy thử.

Dùng `docker compose run --rm --no-deps` với service `airflow-worker`,
mount chỉ đọc `src/` và `configs/` hiện tại, đặt `PYTHONPATH=/opt/crawler/src`,
chạy `airflow dags test crawl_itviec_daily`. Lần khởi động đầu bỏ qua entrypoint
nên thiếu user cho UID 1000 và dừng trước crawl. Giữ entrypoint mặc định đã
giải quyết lỗi. Chỉ có một lần crawl live trong phép thử này.

Agent tạm đã dừng, container tạm đã được gỡ, DAG vẫn pause. Worker chính
vẫn ở fixture, image cũ thiếu AgentFetcher và profile live. Cấu hình Compose
trên đĩa đã đặt live, cần lưu ý trước khi tạo lại worker.

## Đề nghị Claude review

1. Chốt tiêu chí thành công cho một lần lấy mẫu có giới hạn. Giữ nguyên
   `INCOMPLETE` trong manifest. Không coi mọi mã 1 là thành công vì có thể
   che lỗi chặn truy cập hoặc thiếu dữ liệu. Không suy ra tin bị gỡ từ run này.
2. Trước khi bật lịch, đồng bộ code Windows và WSL, build lại image, cấu hình
   token hai bên và kiểm tra vòng đời agent. Xác minh qua scheduler và Celery
   worker chính bằng một lần chạy được phê duyệt.
3. SQLite WSL hiện có 20 detail đã done. Run tiếp theo có thể bỏ qua các
   detail đó theo cơ chế dedup. Giữ nguyên state khi đánh giá hành vi này.
