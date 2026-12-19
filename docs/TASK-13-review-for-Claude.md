# TASK-13 · Bàn giao backfill thủ công

## Phạm vi

- `configs/backfill/{itviec,saramin,joboko}.yaml` chỉ khác profile live ở
  ngân sách 30 trang, 650 request, 5400 giây và ngưỡng trang cũ 0. Giữ
  delay 3 giây. Không sửa profile daily hay tạo backfill VietnamWorks.
- `dags/crawl_itviec_daily.py` dùng chung hàm tạo DAG. Ba DAG
  `backfill_<source>` có schedule None, pause khi tạo, một run đồng thời,
  không catchup, không retry và timeout hai giờ. ID và lịch daily giữ nguyên.
- `guard` chỉ cho đi tiếp khi lệnh liệt kê daily đang chạy thành công và
  trả mảng JSON rỗng. Để xử lý trường hợp daily khởi chạy sau guard,
  cả hai bước crawl giữ khóa `flock -n` theo nguồn cạnh SQLite trong
  volume chung. Tranh khóa làm task dừng trước khi gọi crawler. Khóa
  bảo vệ bước dùng frontier, không khóa bước health hay verify.
- `src/crawler/cli.py` và `src/crawler/state/db.py` bổ sung
  `python -m crawler status itviec`. Truy vấn nhóm theo kind và status
  trên toàn nguồn bằng SQLite mode=ro. Không tạo database hay schema.
- Cập nhật `tests/unit/test_dags.py`, thêm `tests/unit/test_status.py`,
  cập nhật README, SYSTEM_DESIGN và WORKLOG.

## Kết quả offline

- `python -m pytest tests/unit/test_dags.py tests/unit/test_status.py -q -rs`
  đạt 22 test, bỏ qua DagBag do thiếu Airflow.
- `python -m pytest -q --ignore=tests/unit/test_cli.py --deselect=tests/unit/test_smoke.py::test_env_config -rs`
  đạt 457 test và 23 subtest, bỏ qua DagBag. Bộ unit cùng phạm vi cho
  kết quả tương tự. Smoke test bị loại vì đọc file môi trường thật.
- 17 test CLI đạt riêng trong bản sao tạm chỉ đổi tên file cấu hình giả
  thành `settings.fixture`. Không chạy trọn bộ nguyên trạng.
- Test shell dùng stub cho Airflow và curl. Đã kiểm tra lỗi CLI, JSON sai,
  daily đang chạy, khóa bị chiếm, và SQLite tạm trống, có dữ liệu hoặc thiếu.

## Trước lần vận hành đầu

Kiểm tra worker có lệnh `flock`, volume state dùng chung ghi được,
profile backfill trong image và cú pháp
`airflow dags list-runs -d crawl_itviec_daily --state running -o json`
được phiên bản triển khai hỗ trợ. Khi chưa xác minh được, guard dừng.
Không chạy live, không thao tác dịch vụ hay DAG trong task này.

README mục **Backfill một lần** hướng dẫn theo dõi pending và xác minh
đúng run. Nếu gặp 401, 403 hoặc 429, dừng dù còn pending. Hàng đợi trống
không chứng minh đã hết tin khi chạm giới hạn trang.
