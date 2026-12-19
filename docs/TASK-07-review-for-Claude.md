# TASK-07 · Bàn giao JobOKO cho Claude

**Đề nghị review bản offline.** Profile chỉ cho phép `vn.joboko.com`,
tắt live, delay 3 giây, giới hạn 3 trang và 40 request. Không đổi engine.

## Bằng chứng phân trang

Script đọc từng khối 4 KiB. Ba listing không có JSON-LD, mỗi trang có
10 ID khác nhau, giao từng cặp rỗng. `objReportUrl` của trang đầu ghi
`/jobs?ind=124&p=1`. Canonical trỏ tới trang ngành nghề chung nên seed là
`https://vn.joboko.com/jobs?ind=124&p=1`. Mỗi trang có đúng một anchor
`/jobs?ind=124&p=N` với N lần lượt là 2, 3 và 4. Không thấy tổng số trang
đáng tin cậy. Adapter ưu tiên href khớp bộ lọc và trang kế tiếp, dự phòng
bằng cách tăng `p`. Khi ID lặp hết trong run, adapter trả `NO_NEW_JOBS`.
Hai slug khác nhau cho cùng ID gây lỗi. Không gộp tin giữa các nguồn.

## Sáu detail từ 20 mẫu

| ID | Bằng chứng trong baseSalary |
|---|---|
| 6367796 | 2 - 3 triệu VNĐ, MONTH |
| 6801710 | Thu nhập 9tr - 12tr |
| 6866937 | 250 - 600 Triệu VND/Năm, YEAR |
| 6867299 | Thỏa Thuận, thiếu cả hai cận |
| 6880900 | 13.000.000 - 40.000.000 VND |
| 6883577 | Tối đa 30 Triệu VND, thiếu cả hai cận |

Builder chọn tệp đầu theo tên trong mỗi nhóm, lọc mô tả và bỏ tài nguyên
ngoài. Adapter giữ toàn bộ JobPosting nhận được, kể cả min/max khi có.
Ngày, đơn vị và chu kỳ giữ nguyên. Không suy ra cận từ văn bản hay quy đổi
lương năm. Trường experienceRequirements vắng mặt trong cả 20 mẫu.

## Kiểm chứng và giới hạn

- `python scripts/build_joboko_fixtures.py` tạo lại 16 tệp cùng SHA-256.
  Grep không phát hiện thông tin liên hệ, khóa hay script ngoài JSON-LD
  theo các mẫu kiểm tra.
- `python -m pytest tests/unit/test_joboko_adapter.py -q` đạt 28 test.
  `python -m pytest -q` đạt 399 test và 23 subtest, bỏ qua 1 do thiếu Airflow.
- Engine local ghi manifest `INCOMPLETE / MAX_PAGES`. Trong 33 request
  fixture có 3 listing, 6 detail thành công và 24 detail thiếu fixture.
- Khi review, kiểm tra trước liên kết trang 4 và hai mẫu thiếu cận.
  Chưa có bằng chứng về trang cuối. Engine hiện coi `NO_NEW_JOBS` là
  kết thúc tự nhiên, nên cần xem lại tiêu chí đủ dữ liệu trước khi chạy live.
