# TASK-06 và Addendum · Bàn giao Saramin cho Claude

**Đề nghị review bản offline.** Adapter đã lấy đúng 15 URL trong mẫu và
trích xuất được cả 5 detail đã chọn. Điểm cần xác nhận trước khi dựa vào
phân trang là tên tham số thực tế khi người dùng chọn trang 2 trên trình duyệt.
`options.page_param: page` là mặc định theo Addendum. Live vẫn tắt.

## Bằng chứng từ listing

- Script đọc theo khối nhỏ. Hai khai báo JSON-LD là `Organization` và
  `WebSite`. Không có `ItemList`. Các nút chuyển trang không có `href`.
- Khối Next.js chứa `meta` có 15 `detail_url` việc làm khớp 15 URL metadata.
  Quét tất cả script sẽ lấy thêm một tin ngoài danh sách. Adapter chỉ dùng
  khối chứa thông tin phân trang, không dùng API hay `owned_id`.
- Mẫu cho thấy `total=63`, `per_page=15`, `current_page=1`, `last_page=5`.
  Adapter giữ bộ lọc, thay tham số trang, dừng ở `LAST_PAGE` hoặc
  `NO_NEW_JOBS`. Engine áp dụng ngân sách một trang. Chỉ trang 1 có HTML
  thật, các test trang sau dùng dữ liệu mô phỏng.

## Fixture và nguồn gốc dữ liệu

Cả 15 detail đều có một JobPosting. Có 14 tin ghi Negotiable và một tin
công khai lương. Script chọn năm mẫu theo đặc điểm sau.

| ID | Lý do chọn |
|---|---|
| 2142422 | Negotiable, VND |
| 2146486 | Negotiable, USD |
| 2149146 | Khoảng lương công khai bằng VND |
| 2147762 | Thiếu experienceRequirements |
| 2148541 | Nhiều giá trị employmentType |

ID là chuỗi chữ số cuối slug. Adapter giữ nguyên JobPosting trong payload,
không chuyển đổi lương hay ngày. Các file expected lấy từ cùng mẫu, nên
cần review riêng tính đúng đắn của ánh xạ. Test mô phỏng thiếu JobPosting
và thiếu lương trong bộ nhớ.

## Kết quả kiểm chứng ngày 19/12/2026 UTC

- `python -m pytest tests/unit/test_saramin_adapter.py -q` đạt 27 test.
- `python -m pytest tests/unit -q` và `python -m pytest -q` đều đạt 371 test,
  23 subtest và bỏ qua 1 test DagBag vì thiếu Airflow.
- Test engine với SQLite và local storage xác nhận 16 request, 5 tin và
  10 lỗi thiếu fixture. Run là `INCOMPLETE / MAX_PAGES`. Theo TASK-04,
  `verify` phải từ chối run này vì số lỗi lớn hơn 0.
- Đã tạo lại fixture và quét mẫu thông tin nhạy cảm. Không gọi website
  bên ngoài. Không có profile live cho Saramin.

## Điểm cần Claude kiểm tra

1. Đối chiếu `src/crawler/sources/saramin.py` với
   `tests/unit/test_saramin_adapter.py`, nhất là cách giới hạn URL theo
   khối chứa meta, phát hiện xung đột ID và dừng khi trang lặp.
2. Xem `scripts/build_saramin_fixtures.py` và `tests/fixtures/saramin/`.
   Chỉ dùng fixture đã rút gọn để review, không đưa HTML thô vào Git.
3. Chờ người dùng xác nhận URL trang 2. Nếu tên tham số khác, cập nhật
   `configs/sources/saramin.yaml` và test tương ứng. Nếu URL không đổi,
   cần thêm bằng chứng trước khi quyết định cách phân trang. Giữ live tắt.
