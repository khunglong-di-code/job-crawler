# Crawler Platform — Thiết kế hệ thống thu thập tin tuyển dụng

**Phạm vi MVP · 19/12/2026**

[Chức năng](#11-sơ-đồ-chức-năng) · [Lịch và DAG](#2-điều-phối-bằng-airflow) · [Kiến trúc](#3-kiến-trúc-và-dữ-liệu) · [Vận hành](#4-vận-hành-và-kiểm-tra)

Hệ thống thu thập tin tuyển dụng IT từ nhiều nguồn, lưu phản hồi gốc và
dữ liệu trích xuất vào MinIO. Mỗi tin có thể truy ngược về trang nguồn và
lần thu thập. Airflow điều phối hai công việc chính là **cập nhật hằng ngày**
và **lấy bổ sung tin cũ theo yêu cầu** (backfill).

Ba nguồn có cấu hình chạy thật là **ITviec, Saramin và JobOKO**. VietnamWorks
có bộ xử lý và dữ liệu kiểm thử offline. Chế độ chạy thật đang tắt do API
trả HTTP 403.

## 1. Phạm vi chức năng

### 1.1 Sơ đồ chức năng

Mỗi nhánh dưới đây là một nhóm chức năng. Thứ tự thực thi được trình bày
riêng ở [mục 2](#2-điều-phối-bằng-airflow).

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    P["Crawler Platform"] --> A["Điều phối"]
    P --> B["Thu thập"]
    P --> C["Kiểm soát dữ liệu"]
    A --> A1["Cập nhật theo lịch<br/>Lấy tin cũ"]
    B --> B1["Duyệt và lọc URL<br/>Trích xuất tin"]
    C --> C1["Theo dõi hàng đợi<br/>Xác minh dữ liệu"]
    classDef platform fill:#153957,stroke:#153957,color:#ffffff
    classDef sectionTitle fill:#e0f2fe,stroke:#4282a6,color:#143854
    class P platform
    class A,B,C sectionTitle
```

| Nhu cầu | Cách thực hiện | Kết quả cần xem |
|---|---|---|
| Lấy tin mới mỗi ngày | DAG daily của từng nguồn | Số tin mới và lý do dừng |
| Lấy các tin cũ còn hiển thị | DAG backfill của từng nguồn | Số trang đã duyệt và số request còn chờ |
| Kiểm tra tiến độ | Lệnh `crawler status` | Trạng thái hàng đợi SQLite theo loại request |
| Đối chiếu một lượt chạy | Task `verify_run` hoặc lệnh `crawler verify` | Manifest và sự tồn tại của các tệp trên MinIO |
| Truy vết một tin | Đi từ bản ghi trích xuất qua `raw_key` | Phản hồi gốc của đúng lượt chạy |

### 1.2 Kết quả đã kiểm chứng

Một lượt thử trực tiếp trên **Airflow worker** bằng `airflow dags test`
đã chạy lần lượt ba DAG qua Windows Fetch Agent. Mỗi nguồn được giới hạn
một trang danh sách trong lần thử này.

| Nguồn | Request | Tin trích xuất | Lỗi | Xác minh |
|---|---:|---:|---:|---|
| ITviec | 21 | 20 | 0 | Đạt |
| Saramin | 16 | 15 | 0 | Đạt |
| JobOKO | 11 | 10 | 0 | Đạt |
| **Tổng** | **48** | **45** | **0** | **3/3 nguồn** |

MinIO chứa 48 phản hồi gốc, 45 tệp JSON trích xuất và 3 manifest.
Mỗi tin có tiêu đề và liên kết về phản hồi gốc. Số 45 được tính theo
từng nguồn, có thể bao gồm cùng một vị trí tuyển dụng đăng ở nhiều nơi.

**Giới hạn của phép thử.** Lượt trên dùng SQLite riêng và cổng thử 8766.
Cả ba manifest ghi `INCOMPLETE / MAX_PAGES`. Kết quả xác nhận đường truyền
và lưu trữ của mẫu một trang. Quy tắc dừng sau hai trang cũ và backfill
nhiều trang mới được kiểm thử offline.

## 2. Điều phối bằng Airflow

### 2.1 Danh mục sáu DAG

Mỗi nguồn đang bật có một DAG daily và một DAG backfill độc lập.
Giờ trong bảng là giờ Việt Nam (`Asia/Ho_Chi_Minh`). Đây là lịch cấu hình.
DAG chỉ được lập lịch khi người vận hành đã bật nó trong Airflow.

| Nguồn | DAG hằng ngày | Giờ chạy | DAG thủ công |
|---|---|---:|---|
| ITviec | `crawl_itviec_daily` | 01:00 | `backfill_itviec` |
| Saramin | `crawl_saramin_daily` | 01:30 | `backfill_saramin` |
| JobOKO | `crawl_joboko_daily` | 02:00 | `backfill_joboko` |

Các DAG daily cách nhau 30 phút. Một lượt kéo dài vẫn có thể trùng giờ
với nguồn khác. Windows Fetch Agent lần lượt xử lý từng request ra ngoài.

### 2.2 DAG hằng ngày

Mỗi cột là một DAG độc lập. Đọc từ trên xuống dưới. Task tiếp theo
chỉ chạy khi task trước thành công.

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    I["01:00 · ITviec"] --> IH["check_agent"] --> IC["crawl_itviec"] --> IV["verify_run"]
    S["01:30 · Saramin"] --> SH["check_agent"] --> SC["crawl_saramin"] --> SV["verify_run"]
    J["02:00 · JobOKO"] --> JH["check_agent"] --> JC["crawl_joboko"] --> JV["verify_run"]
    classDef start fill:#153957,stroke:#153957,color:#ffffff
    classDef work fill:#e0f2fe,stroke:#4282a6,color:#143854
    classDef verify fill:#dcfce7,stroke:#319567,color:#14532d
    class I,S,J start
    class IC,SC,JC work
    class IV,SV,JV verify
```

1. **Kiểm tra kết nối.** `check_agent` gọi `/health` từ worker và kiểm tra
   nguồn cần chạy có trong danh sách `sources`.
2. **Thu thập.** Task `crawl_<source>` đọc lịch sử SQLite, duyệt các trang,
   tải chi tiết mới và ghi dữ liệu. Sau hai trang liên tiếp chỉ có tin đã
   xử lý, hệ thống có thể dừng sớm với `CAUGHT_UP`.
3. **Xác minh.** Task `verify_run` lấy ID lượt crawl qua XCom để kiểm tra
   đúng manifest, kể cả khi có lượt khác xuất hiện hoặc đã qua nửa đêm UTC.

### 2.3 DAG backfill thủ công

Cả ba DAG backfill dùng chung luồng dưới đây. Ví dụ này dùng tên task
của `backfill_itviec`. Hai nguồn còn lại dùng `crawl_saramin` và
`crawl_joboko` ở bước thu thập.

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    G{"guard<br/>Daily đang rảnh?"} -->|Có| H["check_agent"]
    G -->|Không hoặc chưa rõ| X["Dừng backfill"]
    H --> C["crawl_itviec"] --> V["verify_run"]
    classDef gate fill:#fef3c7,stroke:#c98b18,color:#713f12
    classDef stop fill:#fee2e2,stroke:#c45656,color:#7f1d1d
    classDef work fill:#e0f2fe,stroke:#4282a6,color:#143854
    classDef verify fill:#dcfce7,stroke:#319567,color:#14532d
    class G gate
    class X stop
    class C work
    class V verify
```

`guard` kiểm tra có lượt daily cùng nguồn đang chạy hay không. Nếu không
đọc được trạng thái, backfill dừng. Trong lúc thu thập, daily và backfill
còn dùng chung một khóa theo nguồn. Nếu daily bắt đầu sau bước guard,
chỉ một task crawl được quyền sử dụng hàng đợi của nguồn đó.

Backfill đi qua cả các trang đã biết để tìm tin cũ hơn. Các chi tiết
đã lưu thành công vẫn được bỏ qua. Ví dụ, 25 trang chứa 500 tin chưa
từng tải cần khoảng 525 request. Với thời gian chờ 3 giây giữa các request,
dự kiến một lượt mất khoảng 30–40 phút, tùy tốc độ phản hồi.

### 2.4 Ngân sách chạy

| Thông số | Daily | Backfill |
|---|---:|---:|
| Cách khởi chạy | Theo lịch | Thủ công |
| Số trang danh sách tối đa | 5 | 30 |
| Tổng số request tối đa | 100 | 650 |
| Thời gian crawl tối đa | 60 phút | 90 phút |
| Dừng sau các trang cũ liên tiếp | 2 trang | Tắt |
| Khoảng nghỉ giữa request cùng nguồn | 3 giây | 3 giây |
| Timeout của từng task Airflow | 1 giờ | 2 giờ |

Giới hạn nào đến trước sẽ quyết định việc dừng. Ví dụ, 5 trang ITviec
với 20 tin mới mỗi trang cần 105 request để tải đủ danh sách và chi tiết.
Với ngân sách 100 request, lượt daily có thể còn chi tiết trong hàng đợi.

## 3. Kiến trúc và dữ liệu

### 3.1 Sơ đồ triển khai

Airflow điều phối công việc trong Docker. Worker chạy crawler, quản lý
trạng thái và ghi dữ liệu. Windows Fetch Agent là dịch vụ HTTP nội bộ
chịu trách nhiệm gửi request tới các website.

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    A["Airflow Scheduler"] -->|Celery và Redis| W["Airflow Worker · Crawler"]
    W --> Q[("SQLite · Trạng thái")]
    W -->|HTTP nội bộ| F["Windows Fetch Agent"]
    W --> M[("MinIO · Dữ liệu")]
    F -->|HTTPS| S["ITviec · Saramin · JobOKO"]
    classDef core fill:#153957,stroke:#153957,color:#ffffff
    classDef store fill:#e0f2fe,stroke:#4282a6,color:#143854
    classDef fetch fill:#fef3c7,stroke:#c98b18,color:#713f12
    class W core
    class Q,M store
    class F fetch
```

| Thành phần | Trách nhiệm | Dữ liệu quản lý |
|---|---|---|
| Airflow và PostgreSQL | Lập lịch, theo dõi DAG và task | Lịch sử điều phối, trạng thái task, XCom |
| Celery và Redis | Phân phối task đến worker | Hàng đợi task Airflow |
| Crawler trong worker | Duyệt trang, kiểm tra phản hồi, trích xuất tin | Trạng thái xử lý của lượt crawl |
| SQLite | Duy trì hàng đợi request qua nhiều lượt | Bảng `runs` và `frontier` |
| MinIO | Lưu dữ liệu phục vụ xử lý về sau | Raw, extracted, manifest |
| Windows Fetch Agent | Kiểm tra quyền truy cập, gửi request theo nguồn | Phiên HTTP và giới hạn tốc độ của từng nguồn |

**Hai hàng đợi có vai trò khác nhau.** Redis giúp Airflow giao một task
như `crawl_itviec` cho worker. SQLite giúp crawler trong task đó biết URL
nào còn phải tải.

### 3.2 Cấu hình và chế độ chạy

| Thư mục | Mục đích | Điều kiện |
|---|---|---|
| `configs/sources/` | Kiểm thử bằng dữ liệu mẫu | Tắt truy cập website |
| `configs/live/` | Cập nhật hằng ngày | Profile nguồn được bật |
| `configs/backfill/` | Lấy bổ sung tin cũ | Dùng cùng tên miền và chính sách với daily |

CLI mặc định dùng fixture. Để chạy thật, nguồn phải được bật, môi trường
phải có `CRAWLER_MODE=live` và profile phải có `live_enabled: true`.
Mỗi profile định nghĩa URL đầu tiên, tên miền được phép, timeout, ngân sách
và tùy chọn riêng của nguồn.

### 3.3 Định danh và chống trùng

| Định danh | Phạm vi | Công dụng |
|---|---|---|
| `run_id` | Một lần chạy crawler | Liên kết log, trạng thái SQLite và manifest |
| `request_key` | Phương thức HTTP, URL chuẩn hóa và mã băm body | Chống tải trùng và đặt tên tệp |
| `source_job_id` | Một tin trong một nguồn | Giữ ID dạng chuỗi, kể cả số 0 đầu |
| `raw_key` | Một phản hồi đã lưu | Truy ngược từ bản ghi trích xuất về dữ liệu gốc |

Header không tham gia `request_key`. Hai trang API có cùng URL nhưng khác
body POST có khóa khác nhau. Các nguồn HTML dùng khóa request để bỏ qua
chi tiết đã hoàn tất. Với API, engine kiểm tra cặp `(source, source_job_id)`
trong lượt chạy và báo lỗi nếu cùng ID trỏ đến các URL khác nhau.
Hệ thống chưa gộp các tin tương đương giữa các nguồn.

### 3.4 Lớp truyền tải

- `FixtureFetcher` phát lại dữ liệu cục bộ theo chỉ mục `index.json`.
- `RequestsFetcher` kiểm tra tên miền, giới hạn tốc độ và xử lý lỗi tạm.
- `AgentFetcher` chuyển request từ worker tới Windows qua `POST /fetch`.
  Worker không tự lặp lại request đã giao cho dịch vụ Windows.

Dịch vụ Windows xác thực cả `GET /health` và `POST /fetch` bằng
`X-Agent-Token`. Mỗi nguồn có phiên HTTP và bộ giới hạn tốc độ riêng.
Khi khởi động, dịch vụ từ chối ID trùng, tên miền chồng lấn và profile
bị tắt. Mỗi URL phải khớp đúng một profile. Dịch vụ giới hạn request
ở 1 MiB và phản hồi ở 10 MiB.

### 3.5 Kiểm tra phản hồi

| Tín hiệu | Phân loại | Hành động |
|---|---|---|
| HTTP 2xx, cấu trúc hợp lệ | `OK` | Lưu phản hồi và xử lý nội dung |
| HTTP 2xx, thiếu cấu trúc bắt buộc | `SCHEMA_ERROR` | Giữ raw để điều tra và ghi lỗi |
| Phản hồi không có nội dung | `EMPTY` | Ghi lỗi request |
| HTTP 401 | `AUTH_REQUIRED` | Dừng lượt chạy |
| HTTP 403 hoặc 429 | `BLOCKED` | Dừng lượt chạy |
| HTTP 404 hoặc 410 | `NOT_FOUND` | Đánh dấu request thất bại vĩnh viễn |
| Timeout, mất kết nối hoặc HTTP 5xx | `TRANSIENT` | Thử lại có giới hạn và hẹn xử lý nếu còn lượt |
| Lỗi HTTP khác | `HTTP_ERROR` | Xử lý theo số lần thử còn lại của hàng đợi |

**Không thử lại HTTP 401, 403 hoặc 429.** Khi website từ chối truy cập,
dừng nguồn và kiểm tra quyền truy cập trước khi xem xét vận hành tiếp.
Phân biệt một phản hồi rỗng do lỗi với một danh sách hợp lệ có 0 tin.
Trường hợp thứ hai có thể là bằng chứng đã đến cuối danh sách.

### 3.6 Xử lý theo từng nguồn

| Nguồn và tên miền | Cách tìm tin | Phân trang | ID tin |
|---|---|---|---|
| ITviec · `itviec.com` | JSON-LD `ItemList`, dự phòng bằng liên kết HTML | `?page=N` | Dãy số cuối URL |
| Saramin · `saramin.vn` | `detail_url` trong dữ liệu Next.js | `current_page`, `last_page` và tham số `page` | Dãy số cuối URL |
| JobOKO · `vn.joboko.com` | Liên kết HTML có hậu tố `-xvi` và ID | `?p=N` | Dãy số sau `xvi` |
| VietnamWorks · `ms.vietnamworks.com` | POST tìm kiếm, xử lý offline | `page` trong body, bắt đầu từ 0 | `jobId` |

Ba nguồn HTML lấy khối JSON-LD `JobPosting` từ trang chi tiết. Sự hiện diện
của khối này được ghi là `schema_present`, chưa đủ để khẳng định mô tả đầy đủ.
VietnamWorks trả nhiều tin ngay trong kết quả tìm kiếm. Mô tả và yêu cầu
công việc được đánh dấu `partial`.

Adapter phân tích dữ liệu trong bộ nhớ. Engine chịu trách nhiệm tải,
ghi trạng thái và lưu tệp. Các hàm `seed_requests`, `check_content`,
`discover`, `extract` và `normalize` tạo giao diện chung. Nguồn có dữ liệu
ngay trong trang API có thể dùng thêm `listing_records`.

### 3.7 Trạng thái trong SQLite

Bảng `runs` ghi thời điểm bắt đầu, kết thúc, nguồn, trạng thái và lý do
dừng. Bảng `frontier` lưu từng request, loại trang, số lần thử, thời điểm
được thử tiếp và lỗi gần nhất. Cơ sở dữ liệu dùng WAL để hỗ trợ đọc
trong lúc worker ghi.

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    P["pending<br/>Chờ xử lý"] -->|Worker nhận việc| I["in_progress<br/>Đang xử lý"]
    I --> D["done<br/>Đã lưu kết quả"]
    I --> R["pending<br/>Chờ thử lại"]
    I --> X["dead<br/>Lỗi vĩnh viễn hoặc hết lượt"]
    classDef wait fill:#fef3c7,stroke:#c98b18,color:#713f12
    classDef work fill:#e0f2fe,stroke:#4282a6,color:#143854
    classDef ok fill:#dcfce7,stroke:#319567,color:#14532d
    classDef stop fill:#fee2e2,stroke:#c45656,color:#7f1d1d
    class P,R wait
    class I work
    class D ok
    class X stop
```

Nhánh `pending` ở dưới đưa request về cùng hàng đợi ban đầu để thử lại.
Khi bắt đầu lượt mới, engine đưa request bị gián đoạn về hàng chờ và
mở lại trang danh sách. Các chi tiết `done` được giữ qua nhiều lượt.
Bộ đếm của `status` phản ánh toàn bộ hàng đợi của nguồn, còn số liệu
trong manifest mô tả lượt chạy được chọn.

### 3.8 Dữ liệu lưu trên MinIO

| Nhóm | Đường dẫn tương đối trong bucket |
|---|---|
| Phản hồi gốc | `raw/<source>/<YYYY-MM-DD>/<run_id>/<request_key>.html` |
| Tin đã trích xuất | `extracted/<source>/<YYYY-MM-DD>/<run_id>/<request_key>.json` |
| Tổng kết lượt chạy | `manifests/<source>/<YYYY-MM-DD>/<run_id>.json` |

Ngày phân vùng dùng UTC. Raw giữ nguyên nội dung phản hồi. Theo quy ước
khóa hiện tại, phản hồi JSON của API cũng mang đuôi `.html`.
Mỗi tệp extracted là một mảng gồm các bản ghi của cùng request.

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    M["Manifest của lượt chạy"] -->|extracted_keys| E["Tệp JSON"]
    E -->|raw_key| R["Phản hồi gốc"]
    E -->|canonical_url| U["URL tin tuyển dụng"]
    classDef core fill:#153957,stroke:#153957,color:#ffffff
    classDef work fill:#e0f2fe,stroke:#4282a6,color:#143854
    class M core
    class E work
```

Một bản ghi giữ nguồn, ID tin, URL, thời điểm tải, ID lượt chạy, khóa
raw, cảnh báo và payload gốc. Nền tảng giữ nguyên cách nguồn biểu diễn
lương, tiền tệ, chu kỳ trả lương và ngày tháng. Trường vắng mặt không
được tự gán bằng 0. Lớp xử lý sau có thể đọc lại payload khi quy tắc
chuẩn hóa thay đổi.

### 3.9 Quy trình xử lý và điều kiện dừng

1. **Khởi tạo.** Mở lượt chạy, khôi phục request bị gián đoạn và đưa
   trang đầu vào hàng đợi.
2. **Nhận việc.** Kiểm tra ngân sách, lấy một request và chuyển nó sang
   `in_progress` trong cùng thao tác SQLite.
3. **Tải và kiểm tra.** Fetcher lấy phản hồi. Bộ kiểm tra chung phân loại
   HTTP, sau đó adapter kiểm tra cấu trúc riêng của nguồn.
4. **Xử lý.** Trang danh sách sinh URL chi tiết và trang kế tiếp.
   Trang chi tiết sinh bản ghi thô. Trang API có thể sinh nhiều bản ghi.
5. **Ghi kết quả.** Lưu dữ liệu cần thiết trước khi đánh dấu `done`.
   Khi kết thúc, engine cập nhật `runs` và ghi manifest sau cùng.

**Cách nhận biết một trang cũ.** Trước khi thêm URL vào hàng đợi, engine
tra khóa của từng request chi tiết. Trang phải có ít nhất một URL và tất
cả URL đều đã `done`. Chỉ một URL chưa biết, đang chờ, đang xử lý hoặc
`dead` cũng làm bộ đếm trở về 0.

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    A["Trang có URL chi tiết"] --> B{"Tất cả đã done?"}
    B -->|Chưa| C["Đặt bộ đếm về 0"]
    B -->|Rồi| D["Tăng bộ đếm thêm 1"]
    C --> E{"Đủ 2 trang cũ<br/>liên tiếp?"}
    D --> E
    E -->|Chưa| G["Xét trang kế và ngân sách"]
    E -->|Có| F["Dừng · CAUGHT_UP"]
    classDef gate fill:#fef3c7,stroke:#c98b18,color:#713f12
    classDef finish fill:#dcfce7,stroke:#319567,color:#14532d
    class B,E gate
    class F finish
```

Sơ đồ áp dụng cho ba profile daily. Trang không có URL chi tiết dùng tín
hiệu dừng của adapter. Khi bật ngưỡng, engine chỉ mở lại trang phân trang
khi cần đi tiếp. Ngưỡng 0 tắt cơ chế này. Trang API không áp dụng.

| Trạng thái | Điều kiện điển hình |
|---|---|
| `RUNNING` | Lượt crawl đang xử lý |
| `COMPLETE` | Dừng tự nhiên với `NO_NEXT`, `EMPTY_PAGE`, `LAST_PAGE` hoặc `CAUGHT_UP`, không lỗi và hết việc chờ |
| `INCOMPLETE` | Chạm giới hạn, gặp `NO_NEW_JOBS`, bị chặn, còn lỗi hoặc còn việc chờ |
| `FAILED` | Dịch vụ Windows không khả dụng, bị từ chối bởi chính sách hoặc có ngoại lệ nghiêm trọng |

`CAUGHT_UP` dựa trên lịch sử URL chi tiết trong SQLite.
`NO_NEW_JOBS` cho biết adapter gặp lại toàn bộ ID đã thấy **trong cùng
lượt chạy**. Hai tín hiệu này có độ tin cậy khác nhau. Không suy ra tin
đã bị gỡ từ một lượt `INCOMPLETE`.

### 3.10 Xác minh kết quả

**Vì sao Airflow có thể báo thành công khi crawler ghi `INCOMPLETE`?**
Airflow kiểm tra lượt chạy có tạo ra một mẫu sử dụng được hay không.
Manifest cho biết phạm vi thực tế đã thu thập.

| Trạng thái và lý do | Kết quả khi dữ liệu đầy đủ, không lỗi |
|---|---|
| `COMPLETE` với lý do dừng tự nhiên | Đạt |
| `INCOMPLETE / MAX_PAGES` hoặc `INCOMPLETE / NO_NEW_JOBS` | Đạt đối với mẫu giới hạn |
| `INCOMPLETE / MAX_REQUESTS` hoặc `MAX_RUNTIME` | Không đạt |
| `BLOCKED`, `AUTH_REQUIRED`, `FAILED` | Không đạt |

Để đạt, `counts.errors` phải bằng 0, hàng đợi không còn `pending` hay
`in_progress` và mọi khóa trong `raw_keys`, `extracted_keys` phải tồn tại.
`verify` không sửa trạng thái và không đánh giá độ chính xác từng trường.
Một lượt có thể không sinh tệp extracted mới nếu mọi tin đã được lưu.

### 3.11 Khôi phục sau gián đoạn

SQLite giữ hàng đợi qua các lần chạy. Khi dịch vụ Windows mất kết nối,
engine trả request về `pending` và kết thúc lượt với lỗi. Khi cần kiểm tra
tệp bị thiếu, tùy chọn `run --recover` đối chiếu request `done` với raw
và kiểm tra thêm extracted cho `DETAIL`. Request thiếu đầu ra được đưa
lại vào hàng đợi. Các DAG hiện không tự bật `--recover`.

### 3.12 Cấu hình DAG và giao tiếp giữa các task

[Định nghĩa DAG](../dags/crawl_itviec_daily.py) dùng một hàm tạo chung.
Nguồn chỉ được tạo DAG khi tìm thấy profile live đang bật.

| Thuộc tính | Daily | Backfill |
|---|---|---|
| Mẫu ID | `crawl_<source>_daily` | `backfill_<source>` |
| Lịch | ITviec `0 1 * * *`, Saramin `30 1 * * *`, JobOKO `0 2 * * *` | `schedule=None` |
| Thư mục profile trong worker | `/opt/crawler/configs/live` | `/opt/crawler/configs/backfill` |
| Task đầu | `check_agent` | `guard` |
| Trạng thái khi tạo | Paused | Paused |
| `max_active_runs` | 1 | 1 |
| `catchup` | False | False |
| `retries` của Airflow | 0 | 0 |
| `execution_timeout` | 1 giờ | 2 giờ |

Task crawl chuyển mã thoát 0 hoặc 1 sang bước xác minh và đưa `run_id`
của crawler vào XCom. Mã khác hoặc thiếu ID làm task thất bại. ID này
khác với ID của DAG run do Airflow cấp. Khóa `flock` nằm cạnh tệp SQLite
trên volume dùng chung, chỉ giữ trong thời gian task crawl sử dụng nguồn.

### 3.13 Lệnh kiểm tra

Chạy các lệnh dưới đây từ thư mục `infra/airflow/` trong WSL. Thay
`RUN_ID` bằng ID crawler trong log. Có thể thay `itviec` bằng `saramin`
hoặc `joboko`.

**Xem tiến độ của nguồn**

```bash
docker compose exec airflow-worker python -m crawler status itviec
```

**Xác minh kết quả một lượt cụ thể**

```bash
docker compose exec airflow-worker python -m crawler verify itviec \
  --storage minio --env-file /dev/null --run-id RUN_ID
```

`status` chỉ đọc SQLite. `verify` đọc manifest và kiểm tra các object trong
kho lưu trữ. Lệnh thu thập `python -m crawler run <source>` được Airflow
gọi với profile tương ứng. Xem [README](../README.md) để chạy bằng fixture,
cấu hình worker hoặc chuẩn bị một lượt live.

## 4. Vận hành và kiểm tra

### 4.1 Điểm truy cập và cấu hình

| Thành phần | Giá trị mặc định trong cấu hình triển khai |
|---|---|
| Airflow UI | [localhost:8080](http://localhost:8080) |
| MinIO Console | [localhost:19001](http://localhost:19001) |
| MinIO API | `localhost:19000` từ máy chủ, `minio:9000` từ worker |
| Bucket | `crawler-landing` |
| SQLite | `/opt/airflow/state/crawler.db` trong worker, ánh xạ từ `var/state/` |
| Windows Fetch Agent | `127.0.0.1:8765` trên Windows, `host.docker.internal:8765` từ worker |

Worker và dịch vụ Windows dùng cùng giá trị `AGENT_TOKEN`. Chỉ worker
cần thông tin đăng nhập MinIO trong luồng Airflow. Giữ cổng dịch vụ
Windows trên loopback vì HTTP nội bộ không mã hóa thông tin xác thực.
Không đưa khóa, token hoặc dữ liệu thô vào Git.

### 4.2 Trình tự vận hành

1. Đồng bộ mã và profile sang thư mục cục bộ trên Windows. Cập nhật
   image worker và kiểm tra volume trạng thái khi thay đổi cấu hình.
2. Xác nhận MinIO sẵn sàng, dịch vụ Windows đang chạy và worker nhận đủ
   `itviec`, `joboko`, `saramin` từ `/health`.
3. Chọn DAG theo [mục 2](#2-điều-phối-bằng-airflow). Với backfill, ưu tiên
   sau 03:00 và trước 22:00 giờ Việt Nam, tránh trùng lịch daily.
4. Theo dõi từng task, lưu ID lượt crawl và kiểm tra `verify_run`.
   Nếu còn `pending`, kiểm tra lý do dừng trước khi cân nhắc chạy bổ sung.
5. Đối chiếu số trang, số tin và lỗi trong manifest. Kiểm tra mẫu dữ liệu
   bằng cách truy ngược từ bản ghi extracted về tệp raw.

### 4.3 Xử lý sự cố

| Dấu hiệu | Kiểm tra trước |
|---|---|
| `guard` thất bại | Lượt daily đang chạy hoặc lệnh liệt kê lượt chạy không trả JSON hợp lệ |
| `check_agent` thất bại | Kết nối từ worker, token và tên nguồn trong `sources` |
| Không lấy được khóa | Task cùng nguồn đang dùng SQLite, quyền ghi volume hoặc tiện ích `flock` |
| `BLOCKED` hoặc `AUTH_REQUIRED` | Dừng nguồn, kiểm tra quyền truy cập. Không tự động thử lại |
| Crawl thành công nhưng verify thất bại | Đúng ID lượt crawl, lý do dừng, số lỗi, hàng đợi và tệp thiếu |
| Ít tin hơn dự kiến | Lịch sử `done`, số trang, thứ tự hiển thị và ngân sách còn lại |

## 5. Giới hạn và việc cần xác nhận

- **Thứ tự tin.** Chưa có đủ bằng chứng ba nguồn luôn xếp tin mới nhất
  trước. Tin ghim và tin đăng lại có thể che tin mới sau hai trang cũ.
- **Độ phủ.** Backfill chỉ thấy các tin nguồn còn hiển thị trong ngân sách.
  Cần xác nhận tham số trang tiếp theo của Saramin bằng lượt chạy được duyệt.
- **Vòng đời tin.** Chi tiết đã `done` chưa được tải lại định kỳ. Hệ thống
  chưa tự xác định tin hết hạn, chưa chuẩn hóa lương và chưa gộp tin giữa nguồn.
- **Triển khai.** Cần kiểm chứng lịch trên worker chính với cấu hình hiện tại,
  đặc biệt là `guard`, khóa dùng chung và khả năng tiếp tục sau gián đoạn.
  Máy Windows phải hoạt động trong thời gian thu thập.

## 6. Tài liệu và mã nguồn liên quan

| Nội dung | Vị trí |
|---|---|
| Cài đặt và hướng dẫn chạy | [README](../README.md) |
| Lịch, điều kiện chạy và quan hệ giữa các task | [DAG Airflow](../dags/crawl_itviec_daily.py) |
| Tham số của từng nguồn | [Daily](../configs/live/) · [Backfill](../configs/backfill/) |
| Thu thập và điều kiện dừng | [Engine](../src/crawler/core/engine.py) |
| Quy tắc xác minh | [Verdict](../src/crawler/core/verdict.py) |
| Trạng thái request | [Frontier](../src/crawler/state/frontier.py) |
| Xử lý riêng từng nguồn | [Source adapters](../src/crawler/sources/) |
