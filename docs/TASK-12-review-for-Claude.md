# TASK-12 · Dừng khi đã gặp các tin cũ

## Kết quả và điểm cần review

ITviec, Saramin và JobOKO live dùng 5 trang, 100 request, 3600 giây và
`stop_after_old_pages: 2`. Mặc định 0 giữ cách chạy cũ. Không sửa profile
offline, VietnamWorks, adapter, DAG hoặc dịch vụ.

- `Frontier.count_done` tra khóa DETAIL trước khi enqueue. Engine chỉ
  tăng bộ đếm nếu trang có URL chi tiết và mọi khóa đã done. Một URL
  chưa biết, pending, in_progress hoặc dead làm bộ đếm về 0. Trang rỗng
  dùng tín hiệu của adapter. API_PAGE không áp dụng.
- Khi bật ngưỡng, engine đặt lại listing đầu run. `enqueue_page` chỉ mở
  lại trang kế đã kết thúc ở run trước nếu cần đi tiếp. Đặt lại toàn bộ
  PAGINATION ngay từ đầu sẽ khiến trang 3 vẫn chạy sau khi dừng ở trang 2.
  Không thay đổi cơ chế retry của các request đang chờ.
- `CAUGHT_UP` là kết thúc tự nhiên. Run sạch và hết việc chờ đạt COMPLETE.
  Nếu có lỗi thì INCOMPLETE. `core/verdict.py` thực tế có danh sách lý do
  cố định nên cần thêm CAUGHT_UP để verify chấp nhận COMPLETE tương ứng.
  `NO_NEW_JOBS` vẫn chỉ là tín hiệu trong một run.

## Thứ tự tin quan sát từ fixture

| Nguồn | Mới nhất trước | Giới hạn bằng chứng |
|---|---|---|
| ITviec | unknown | 2 listing, thiếu mốc đăng cho toàn bộ 40 URL |
| Saramin | unknown | Chỉ 1 listing, metadata phân trang không xác nhận thứ tự |
| JobOKO | unknown | 3 listing có liên kết kế tiếp, thiếu thời gian đăng theo từng tin |
| VietnamWorks | unknown | Ngoài phạm vi, không đánh giá API_PAGE |

Quét listing theo khối nhỏ, không thấy chỉ dấu sắp xếp hoặc ngày đăng
đủ để xác nhận. Không suy thứ tự từ ID hay vị trí URL. Tin ghim hoặc đăng
lại có thể che tin mới. Hai trang cũ liên tiếp chỉ giảm rủi ro này.
Ngân sách 100 request tính cả detail. Với 5 trang mỗi trang 20 tin mới,
ITviec có thể chạm MAX_REQUESTS trước khi lấy đủ 100 detail.

## Kiểm thử offline

- `tests/unit/test_caught_up.py` đạt 8 test. Giữ nguyên listing fixture và
  mô phỏng trong bộ nhớ các detail còn thiếu để tạo lịch sử done hợp lệ.
  ITviec 2 trang, JobOKO 3 trang ở lượt đầu đều dừng sau 2 trang cũ khi
  chạy lại. Saramin dùng ngưỡng 1 vì chỉ có một listing. Không tải lại
  detail. Các test khác kiểm tra tắt quy tắc, trang trộn, dead, lỗi và rỗng.
- `python -m pytest -q --ignore=tests/unit/test_cli.py --deselect=tests/unit/test_smoke.py::test_env_config -rs`
  đạt 444 test và 23 subtest. DagBag bỏ qua do thiếu Airflow. Không chạy
  smoke test đọc trực tiếp file môi trường thật theo yêu cầu.
- 17 test CLI đạt trong bản sao tạm chỉ đổi tên file cấu hình giả thành
  `settings.fixture`. Không thay đổi test CLI trong repo. Chưa chạy trọn bộ
  nguyên trạng. Không gửi request ngoài loopback của test sẵn có.
