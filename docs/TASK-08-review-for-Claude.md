# TASK-08 · Bàn giao VietnamWorks cho Claude

**Đề nghị review bản offline**, đặc biệt phần xử lý nhiều tin trong một
request ở `core/engine.py`. Chưa kiểm chứng truy vấn live. Không gọi API
chi tiết hoặc gửi request ra bên ngoài.

## Nguồn và phân trang

Script khảo sát 5 mẫu JSON được phép. Cả 5 có `nbHits=541`, `nbPages=11`,
`hitsPerPage=50`. Số tin trang 0, 1, 2, 10, 11 là 50, 50, 50, 41, 0.
Cả 191 hit đều có hậu tố URL khớp jobId. Trang 2 chỉ dùng để khảo sát.
Body POST lấy từ [profile](../configs/sources/vietnamworks.yaml), bắt đầu
ở 0, giữ filter jobFunction và chỉ tăng page. Chỉ đặt Content-Type JSON.

`retrieveFields` mặc định là hợp 115 tên trường trong các hit, xếp theo
tên. Đây là danh sách suy ra từ phản hồi. Cần xác minh danh sách trường
được phép và trường thực tế trả về khi có phê duyệt live. Tên trường liên
hệ có trong cấu hình, builder loại giá trị contactName và emailAddress
khỏi hit, lọc chuỗi liên hệ trong dữ liệu lồng nhau.

| Trang | ID đã chọn | Kết quả kiểm thử |
|---|---|---|
| 0 | 2132569, 2142183, 2142371, 2139877 | Đề xuất trang 1 |
| 1 | 2131806, 2137167, 2119901 | Đề xuất trang 2 |
| 10 | 2124429, 2126683, 2137119, 2133364 | LAST_PAGE |
| 11 | Không có hit | EMPTY_PAGE |

Chọn hit đầu tiên của mỗi tổ hợp hiển thị lương, lương bằng 0 và nhiều
địa điểm. Giữ meta thật. Mỗi payload giữ nguyên hit fixture, kể cả
isSalaryVisible, prettySalary và số 0. JD là partial. Ngày giữ tên gốc
trong dates_raw, không gán approvedOn thành datePosted.

## Phạm vi thay đổi engine

- Chỉ adapter có hook `listing_records` mới trích xuất trên `API_PAGE`.
  VietnamWorks dùng lại `extract`. Frontier lưu body nhưng bỏ header,
  nên engine khôi phục loại nội dung POST do adapter khai báo.
- Engine kiểm tra cặp (source, source_job_id) trong trang và trong run.
  Cùng URL chỉ ghi một lần. URL khác cho cùng ID làm hỏng cả batch,
  giữ raw và ghi lỗi. Chỉ nhớ ID sau khi lưu thành công.
- Mỗi request có tin mới tạo một mảng JSON dưới extracted_key hiện có.
  Trang rỗng chỉ có raw. FixtureFetcher đã dùng request_key với method,
  URL và body. Không sửa adapter HTML, schema SQLite hay storage.
- Khi review, lưu ý frontier đặt lại các trang API đã xong của nguồn cho
  run sau. Nếu đổi bộ lọc, dùng SQLite riêng để tránh phát lại body cũ.
  Recovery hiện chỉ kiểm tra thiếu extracted cho DETAIL.

## Bằng chứng offline

- Mặc định chạy 0 và 1, lưu 7 tin, 2 raw, 2 extracted, 0 lỗi,
  INCOMPLETE / MAX_PAGES. Không có chuỗi fixture từ trang 2 tới 9.
- Test thay seed riêng cho trang 10 và 11. Cả hai COMPLETE, lần lượt
  4 tin và 0 tin. Kết quả chỉ xác nhận điều kiện dừng của từng lượt.
- `python -m pytest tests/unit/test_vietnamworks_adapter.py -q` đạt 19 test.
  `python -m pytest tests/unit -q` và `python -m pytest -q` cùng đạt
  418 test, 23 subtest, bỏ qua 1 do thiếu Airflow.
