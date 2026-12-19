# TASK-10 · Bàn giao agent và DAG bốn nguồn cho Claude

## Quyết định cần Claude chốt trước 01:00 ngày 20/12/2026 giờ Việt Nam

**Đề xuất thay agent cũ ở cổng 8765 bằng agent đa nguồn, giữ nguyên
AGENT_URL của worker.** Chưa thực hiện chuyển cổng. Tại lần kiểm tra cuối
ngày 19/12, lịch ITviec đang bật từ trước. Ba DAG còn lại đang pause.

| Cổng Windows | Health quan sát từ worker | Phạm vi sử dụng |
|---|---|---|
| 8765 | Chỉ có `source=itviec`, thiếu `sources` | Worker mặc định |
| 8766 | `sources` gồm itviec, joboko, saramin, vietnamworks | Ghi đè riêng cho ba lượt thử |

Nếu giữ nguyên, DAG mới sẽ dừng tại `check_agent` trên 8765 vì cần danh
sách `sources`. Lượt ITviec theo lịch thành công trước đây dùng cấu hình cũ.
Phương án khác là đổi cấu hình worker sang 8766 và duy trì agent đó lâu dài.
Phương án 8765 khớp script khởi động và cấu hình Compose hiện có.

1. Claude chốt phương án cổng và thời điểm chuyển khi không có task đang
   chạy. Nếu chưa thể chuyển kịp, cân nhắc tạm pause ITviec để tránh lỗi.
2. Sau khi được duyệt, kiểm tra health từ worker bằng AGENT_URL mặc định,
   xác nhận đủ bốn ID và kiểm chứng một lượt qua scheduler và Celery với
   SQLite chính. Chỉ dừng agent dự phòng sau khi kiểm tra thành công.
3. Đề nghị giữ Saramin và JobOKO ở trạng thái pause đến khi chốt lịch
   từng nguồn. Giữ VietnamWorks pause vì POST search trực tiếp trả 403
   ở cả lần thử profile mới và lần đối chiếu body notebook đã lọc.
   Chưa xác định nguyên nhân. Không chạy DAG VietnamWorks.
4. Compose cảnh báo `FERNET_KEY` trống, worker cũng báo biến tương ứng
   trống. Cần rà soát cấu hình mã hóa Airflow riêng trước khi vận hành dài hạn.

## Bằng chứng chạy thật ngày 19/12/2026

Đã sync bằng PowerShell và robocopy, cài lại package editable trên ổ D,
build lại image và tạo lại worker. Lượt trực tiếp trên Windows lấy 45 tin.
Bảng dưới chỉ tính ba lượt sau qua Windows agent, tránh cộng trùng hai đợt.

| Nguồn | Crawler run ID | Request / raw | Tin / extracted | Lỗi |
|---|---|---:|---:|---:|
| Saramin | `saramin-20261219T054313Z-053cd4` | 16 | 15 | 0 |
| JobOKO | `joboko-20261219T054429Z-acc168` | 11 | 10 | 0 |
| ITviec | `itviec-20261219T054521Z-1bdb04` | 21 | 20 | 0 |

Chạy lần lượt `airflow dags test crawl_<source>_daily` trong worker với
`AGENT_URL=http://host.docker.internal:8766` và SQLite riêng
`/opt/airflow/state/agent-trial-20261219-0543.db`. Cả 9 task thành công.
Chưa kiểm chứng scheduler hoặc Celery với agent mới và trạng thái chính.

Cả ba manifest tại `manifests/<source>/2026-12-19/<run_id>.json` đều
qua verify và giữ `INCOMPLETE / MAX_PAGES` vì giới hạn một trang.
Đọc lại từ MinIO xác nhận đủ 48 raw, 45 extracted, 45 tiêu đề, ID riêng
trong từng nguồn và tham chiếu đúng run cùng raw key. Không suy ra tin bị gỡ.

## Thay đổi TASK-10

- `src/crawler/agent/__main__.py` và `server.py` hỗ trợ lặp `--profile`.
  Mỗi nguồn có session, policy và rate limiter riêng. Một khóa chung
  tuần tự hóa fetch. Từ chối trùng ID, domain trùng hoặc bao nhau lúc
  khởi động. Khi xử lý, URL phải khớp đúng một profile. Health trả danh
  sách ID đã sắp xếp và giữ `source` khi chỉ có một profile.
- `configs/live/{saramin,joboko,vietnamworks}.yaml` giới hạn một trang,
  3 giây giữa request, ngân sách lần lượt 20, 15, 2. Giữ nguyên ITviec và
  mọi profile offline.
- `scripts/sync_to_windows.ps1` đồng bộ từ WSL sang thư mục Windows
  truyền vào. Kiểm tra đích vì /MIR xóa tệp dư ở src và configs.
  `scripts/run_agent_windows.ps1` nạp bốn profile từ ổ cục bộ.
- `dags/crawl_itviec_daily.py` tạo bốn DAG cách nhau 30 phút từ 01:00
  giờ Việt Nam. Health phải chứa nguồn tương ứng. Verify dùng đúng
  run ID từ XCom. Giữ ID và chuỗi task ITviec.
- Cập nhật `tests/unit/test_fetcher_agent.py`, `tests/unit/test_dags.py`,
  `README.md` và `docs/WORKLOG.md`.

## Kiểm thử offline trước khi chạy thật

`python -m pytest tests/unit -q` và `python -m pytest -q` cùng đạt 440 test,
23 subtest và bỏ qua 1 do thiếu Airflow. Test dùng loopback với upstream
giả và stub curl. Test DagBag bị bỏ qua trong môi trường pytest cục bộ.
