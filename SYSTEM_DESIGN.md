# Crawler Platform: Tài liệu hệ thống

## 1. Tổng quan

### 1.1 Mục tiêu

Nền tảng thu thập **tin tuyển dụng IT** từ nhiều trang việc làm Việt Nam, chạy hằng ngày, lưu dữ liệu **thô** vào một landing zone (MinIO) để xử lý sau theo tinh thần lakehouse.

Yêu cầu chính:

- **Modular:** tách **Crawler Core** (dùng chung) khỏi **Source Adapter** (riêng từng trang). Thêm nguồn mới chỉ cần thêm adapter và profile.
- **Khôi phục sau lỗi:** trạng thái hàng đợi lưu bền trong SQLite; run bị ngắt có thể chạy tiếp mà không mất hay lặp dữ liệu.
- **Không trùng lặp:** mỗi request và mỗi tin có định danh ổn định.
- **Truy vết được:** mỗi object trong MinIO gắn với `source`, `run_id`, `request_key`; mỗi run có manifest.
- **Tuân thủ truy cập:** live tắt mặc định, chỉ gọi tên miền được phép, có giới hạn tốc độ và ngân sách, **không vượt cơ chế chặn**.

### 1.2 Phạm vi nguồn

| Nguồn | Kiểu lấy dữ liệu | Trạng thái |
|---|---|---|
| ITviec | HTML + JSON-LD `JobPosting` | ✅ Adapter, ✅ chạy live qua Airflow |
| Saramin | HTML + dữ liệu Next.js nhúng (listing), JSON-LD (chi tiết) | ✅ Adapter, ✅ chạy live qua Airflow |
| JobOKO | HTML (listing không JSON-LD), JSON-LD (chi tiết) | ✅ Adapter, ✅ chạy live qua Airflow |
| VietnamWorks | Search API (POST JSON), không có trang chi tiết | Adapter đã kiểm thử offline, chưa bật DAG live |
| TopCV, NodeFlair | — | ❌ Ngoài MVP: Cloudflare challenge với request thường => sẽ bổ sung playwrite |
| LinkedIn | — | ❌ Ngoài MVP => chặn request nhiều, cần thiết kế lại  |

### 1.3 Công nghệ

| Lớp | Công nghệ |
|---|---|
| Ngôn ngữ | Python 3.12 |
| HTTP, parse | `requests`, BeautifulSoup (`lxml` nếu có, dự phòng `html.parser`) |
| Trạng thái, hàng đợi, retry | SQLite (WAL) |
| Landing zone | MinIO (image `cgr.dev/chainguard/minio`), bucket `crawler-landing` |
| Điều phối | Apache Airflow 3.4.1 (Docker, CeleryExecutor) |
| Truyền tải live | Fetch agent trên Windows (HTTP nội bộ, có token) |
| Test | pytest, fixture offline (429 test) |

### 1.4 Kết quả thu thập dữ liệu ngày 19/12/2026

**Cả ba DAG daily đã chạy thành công trên Airflow.** Ba lượt gần nhất trích xuất
tổng cộng **178 tin** và đều vượt qua bước xác minh dữ liệu trên MinIO.
Các lượt này được kích hoạt thủ công để kiểm tra quy trình daily.

| DAG | Yêu cầu HTTP | Tin trích xuất | Lỗi crawler | `verify_run` |
|---|---:|---:|---:|---|
| `crawl_itviec_daily` | 83 | 78 | 0 | Đạt |
| `crawl_saramin_daily` | 66 | 60 | 0 | Đạt sau khi chạy lại |
| `crawl_joboko_daily` | 45 | 40 | 0 | Đạt |
| **Tổng** | **194** | **178** | **0** | **3/3 đạt** |

Các lượt daily dừng ở giới hạn trang đã cấu hình (`INCOMPLETE / MAX_PAGES`).
Số tin trong bảng được cộng theo nguồn, chưa loại trùng giữa các website.

**Backfill đã hoàn tất.** Theo xác nhận của người vận hành, lượt backfill đã
duyệt đến trang cuối và thu thập thành công toàn bộ dữ liệu trong phạm vi chạy.
Bảng trên chỉ tính các lượt daily. Chưa có manifest backfill trong bản lưu
cục bộ để đối chiếu số trang và số tin thu được.

---

## 2. Kiến trúc tổng thể

### 2.1 Từ trang tuyển dụng đến MinIO

Người vận hành theo dõi và lên lịch crawl qua Airflow. Crawler gửi yêu cầu qua
Windows Fetch Agent. Sơ đồ dưới đây bắt đầu khi trang tuyển dụng trả dữ liệu.

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    W["Trang tuyển dụng<br/>ITviec · Saramin · JobOKO · VietnamWorks"]
    W --> F["Windows Fetch Agent<br/>Chuyển phản hồi HTML hoặc JSON về worker"]
    F --> C["Crawler · kiểm tra phản hồi"]
    C --> R[("MinIO · lưu phản hồi gốc")]
    R --> A["Adapter · xử lý nội dung hợp lệ"]
    A --> L["Phát hiện liên kết mới"]
    A --> E["Trích xuất tin tuyển dụng"]
    L --> Q[("SQLite · hàng đợi")]
    E --> M[("MinIO · lưu JSON đã trích xuất")]
    classDef store fill:#dcfce7,stroke:#319567,color:#14532d
    class R,M store
```

Các mũi tên thể hiện thứ tự xử lý thành công. **Crawler ghi dữ liệu vào MinIO**.
Adapter dùng phản hồi đang có trong bộ nhớ. SQLite theo dõi từng yêu cầu trong
suốt lượt chạy. Khi kết thúc, crawler ghi manifest tổng kết vào MinIO.

**Các nhóm chức năng**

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

### 2.2 Sơ đồ triển khai (máy của người vận hành)

Request thường từ WSL/Docker bị Cloudflare thử thách (`403`, `cf-mitigated: challenge`), còn từ Python Windows thì qua được. Vì vậy **chỉ lớp truyền tải** chạy trên Windows; mọi thứ khác ở WSL/Docker.

**Điều phối và gửi yêu cầu**

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    S["Airflow Scheduler"] --> R["Redis"] --> W["Airflow Worker<br/>crawler-airflow:local"]
    W --> Q["Crawler · nhận việc từ SQLite<br/>var/state/crawler.db"]
    Q --> A["Windows Fetch Agent<br/>host.docker.internal:8765"]
    A --> T["Trang tuyển dụng · nhận yêu cầu HTTP"]
    T --> F["Windows Fetch Agent · trả phản hồi về worker"]
    F --> C["Crawler trên worker · kiểm tra phản hồi"]
    C --> M[("MinIO · lưu dữ liệu qua minio:9000<br/>crawler-network")]
```

Worker chạy trong Docker trên WSL với `CRAWLER_MODE=live`. Airflow dùng PostgreSQL
và DAG Processor trong cùng cụm `infra/airflow`. Worker gửi `X-Agent-Token` tới
dịch vụ Windows chạy bằng `python -m crawler.agent` trong `.venv-win`.

**Giao diện quản trị trên Windows**

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    B["Trình duyệt"] --> U["Airflow UI<br/>airflow-apiserver · 8080"]
    B --> M["MinIO Console<br/>crawler-minio · 19001"]
```

MinIO chạy theo `compose.yaml` ở thư mục gốc. Cổng API trên máy chủ là `19000`.

Ghi chú triển khai:

- Agent chỉ lắng nghe `127.0.0.1`; container gọi qua `host.docker.internal` (`extra_hosts: host-gateway`).
- Worker nằm trong network ngoài `crawler-platform_crawler-network` để gọi MinIO bằng tên `minio:9000`.
- Có **hai bản repo**: bản WSL (nguồn chính, build image) và bản ổ D (chỉ để chạy agent). TASK-10 thêm `scripts/sync_to_windows.ps1` để đồng bộ.

### 2.3 Sơ đồ thành phần (trong package `crawler`)

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    C["cli.py"] --> P["config.py<br/>Settings · SourceProfile"]
    C --> R["run · core/engine.py"]
    C --> V["verify · core/verdict.py"]
    R --> A["Thu thập<br/>fetchers/ · sources/"]
    R --> Q["Trạng thái<br/>state/db.py · frontier.py"]
    R --> S["Lưu trữ<br/>storage/keys.py"]
    A --> B["core/validator.py<br/>normalize/"]
    Q --> I["core/identity.py<br/>request_key"]
    S --> M["Storage · local.py / minio.py<br/>core/manifest.py"]
```

| Nhóm | Thành phần |
|---|---|
| Nguồn | `sources/registry.py` chọn adapter ITviec, Saramin, JobOKO hoặc VietnamWorks theo giao diện `SourceAdapter`. |
| Chuẩn hóa | Adapter dùng các hàm trong `normalize/url.py`, `html.py` và `jsonld.py` tùy loại phản hồi. |
| Truyền tải | `Fetcher` hỗ trợ fixture, HTTP trực tiếp hoặc `AgentFetcher` gọi `agent/server.py` trên Windows qua HTTP. Dịch vụ này dùng `RequestsFetcher`. |
| Khôi phục | `core/recovery.py` xử lý lượt chạy bị gián đoạn. |

---

## 3. Mô tả thành phần

### 3.1 Data contract models (`models.py`)

| Kiểu | Vai trò |
|---|---|
| `FetchRequest` | Một request cần gửi: `source, url, kind, method, headers, body, page_no` |
| `FetchResult` | Kết quả truyền tải: `status_code, headers, body, elapsed_s, fetched_at, error` |
| `ValidationResult` | Phán quyết về một phản hồi (`ValidationVerdict`) |
| `Discovery` | Kết quả khám phá listing: `detail_urls, next_page, stop_reason` |
| `RawJob` | Một tin thô: `source, run_id, fetched_at, raw_key, jd_source, payload, source_job_id, canonical_url, warnings` |
| `JobLocation`, `JobRecord` | Dạng chuẩn hoá tối thiểu (copy giá trị thô, không diễn giải) |
| `SourceProfile` | Cấu hình một nguồn: `base_url, seed_urls, policy, http, budget, url_normalize, options` |
| `AccessPolicy` | `live_enabled` (mặc định **false**), `allowed_domains` |
| `HttpConfig` | Timeout, `max_attempts`, `request_delay_seconds` |
| `CrawlBudget` | `max_pages`, `max_requests`, `max_runtime_seconds` |

Các enum quan trọng:

| Enum | Giá trị |
|---|---|
| `RequestKind` | `LISTING`, `PAGINATION`, `DETAIL`, `API_PAGE` |
| `ValidationVerdict` | `OK`, `BLOCKED`, `AUTH_REQUIRED`, `EMPTY`, `NOT_FOUND`, `TRANSIENT`, `HTTP_ERROR`, `SCHEMA_ERROR` |
| `StopReason` | `NO_NEXT`, `EMPTY_PAGE`, `LAST_PAGE`, `NO_NEW_JOBS`, `MAX_PAGES`, `MAX_REQUESTS`, `MAX_RUNTIME`, `REPEATED_PAGE`, `BLOCKED`, `AUTH_REQUIRED`, `ERROR` |
| `RunStatus` | `RUNNING`, `COMPLETE`, `INCOMPLETE`, `FAILED` |
| `SalaryStatus` | `DISCLOSED`, `NEGOTIABLE`, `UNSPECIFIED`, `HIDDEN` |
| `JDCompleteness` | `schema_present`, `partial` |

### 3.2 Cấu hình (`config.py`, `configs/`)

- **Settings** (từ biến môi trường, fail closed): `CRAWLER_MODE` (`fixture` mặc định, hoặc `live`), `SQLITE_DB_PATH`, `MINIO_ENDPOINT`, `MINIO_BUCKET`, `MINIO_SECURE`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `LOG_LEVEL`; thêm `AGENT_URL`, `AGENT_TOKEN` khi dùng agent.
- **Source profile** (YAML): `configs/sources/<source>.yaml` là bản **offline** (`live_enabled: false`); `configs/live/<source>.yaml` là bản **live** với ngân sách nhỏ.
- Live chỉ chạy khi **cả hai** điều kiện: `CRAWLER_MODE=live` **và** profile có `live_enabled: true`. URL ngoài `allowed_domains` bị từ chối trước khi gửi.

### 3.3 Định danh (`core/identity.py`, `normalize/url.py`)

- **Canonical URL:** chuẩn hoá scheme/host, bỏ tham số theo dõi (`url_normalize.drop_params`, ví dụ ITviec bỏ `lab_feature, track_action, click_source, source, query`).
- **`request_key`** = `sha256(method + canonical URL + hash(body))`. Header không tham gia. Đây là khoá chính của frontier và tên object trong MinIO.
- **Job id** của nguồn luôn là **chuỗi** (giữ số 0 đầu, ví dụ ITviec `0109`). Cùng id mà khác URL thì báo xung đột, không gộp im lặng.

### 3.4 Fetcher (`fetchers/`)

| Fetcher | Dùng khi | Hành vi |
|---|---|---|
| `FixtureFetcher` | `CRAWLER_MODE=fixture` | Đọc file trong `tests/fixtures/<source>/` theo `index.json` (khoá theo `request_key`, hỗ trợ POST) |
| `RequestsFetcher` | live trực tiếp | Kiểm tra policy, nghỉ `request_delay_seconds`, **retry duy nhất ở đây** cho timeout/lỗi kết nối/5xx (backoff 2, 4, 8 giây). Không retry 401/403/429 |
| `AgentFetcher` | live qua Windows (`--fetcher agent`) | Gửi request tới agent, **không tự retry**. Agent không phản hồi hoặc sai token thì ném `AgentUnavailableError` |

Fetch agent (`agent/server.py`, chạy trên Windows):

- `GET /health`, `POST /fetch`; bắt buộc header `X-Agent-Token` (≥ 16 ký tự, so sánh `hmac.compare_digest`).
- Bọc đúng `RequestsFetcher` với policy của profile, nên giới hạn tên miền, nghỉ và retry y hệt chạy trực tiếp.
- Chặn header nhạy cảm từ client (`Host`, `Cookie`, `Authorization`, `User-Agent`...), xoá cookie mỗi lần, giới hạn request 1 MiB và phản hồi 10 MiB, xử lý **tuần tự** (một request ra ngoài tại một thời điểm), không ghi log token hay body.
- Phân biệt "agent từ chối" (`agent_error: policy`) với "site trả 403".

### 3.5 Validator (`core/validator.py`)

Phân loại mỗi `FetchResult` trước khi parse:

| Điều kiện | Verdict | Hệ quả |
|---|---|---|
| Không có phản hồi HTTP (timeout, lỗi kết nối) | `TRANSIENT` | Frontier requeue có backoff |
| 401 | `AUTH_REQUIRED` | **Dừng cả run** |
| 403 hoặc 429 | `BLOCKED` | **Dừng cả run** |
| 404 hoặc 410 | `NOT_FOUND` | Đánh dấu request, không retry |
| 5xx | `TRANSIENT` | Frontier requeue có backoff |
| Mã lỗi khác | `HTTP_ERROR` | Ghi lỗi cho request |
| 2xx nhưng thân rỗng | `EMPTY` | Ghi nhận |
| 2xx, nhưng adapter không thấy cấu trúc mong đợi (`check_content`) | `SCHEMA_ERROR` | Vẫn lưu raw để điều tra |
| 2xx, nội dung đúng | `OK` | Tiếp tục discover/extract |

### 3.6 Source Adapter (`sources/`)

Giao diện chung (`SourceAdapter`):

| Hàm | Việc |
|---|---|
| `seed_requests(profile)` | Sinh request đầu tiên (listing trang 1, hoặc POST API trang 0) |
| `check_content(result)` | Kiểm tra nội dung đặc thù nguồn (có `JobPosting`? có danh sách tin?) |
| `discover(result)` | Từ listing: URL chi tiết, trang kế, lý do dừng |
| `extract(result)` | Từ trang chi tiết: `RawJob` với payload là **JobPosting thô** |
| `normalize(raw)` | Copy giá trị thô sang `JobRecord`, không diễn giải |
| `listing_records(result)` *(tuỳ chọn)* | Nguồn không có trang chi tiết (VietnamWorks): trích nhiều tin từ một trang API |

Đặc tả từng nguồn:

| | ITviec | Saramin | JobOKO | VietnamWorks |
|---|---|---|---|---|
| Host được phép | `itviec.com` | `saramin.vn` | `vn.joboko.com` | `ms.vietnamworks.com` |
| Seed | `/it-jobs` | `/viec-lam/tim-kiem` | `/jobs?ind=124&p=1` | `POST /job-search/v1.0/search` |
| Danh sách tin | JSON-LD `ItemList`, dự phòng anchor | `detail_url` trong khối Next.js có `meta` | Anchor khớp `^/viec-lam-[^/]+-xvi(\d+)$` | `hits` trong JSON |
| Phân trang | `?page=N` | `page_param` (mặc định `page`, **chưa xác nhận**) | `?p=N` (`page=` không chạy) | `page` trong body, từ 0 |
| Bằng chứng trang cuối | Trang rỗng | `current_page >= last_page` | Không có (chỉ `NO_NEW_JOBS`) | `page + 1 >= nbPages` hoặc mảng rỗng |
| Job id | Số cuối slug (chuỗi) | Số cuối slug | Số sau `xvi` | `jobId` |
| Chi tiết | JSON-LD `JobPosting` | JSON-LD `JobPosting` | JSON-LD `JobPosting` | Không có (JD `partial` trong API) |
| Lưu ý | Lương thường ẩn khi chưa đăng nhập; giữ ẩn danh | 14/15 mẫu "Negotiable"; bỏ API vì `owned_id` trùng | Trang tổng hợp, có thể trùng tin nguồn khác | Không xin trường liên hệ; không dùng API chi tiết (401) |

### 3.7 Trạng thái SQLite (`state/`)

```mermaid
erDiagram
    runs ||--o{ frontier : "run_id (lần claim gần nhất)"
    runs {
        TEXT run_id PK
        TEXT source
        TEXT started_at
        TEXT finished_at
        TEXT status
        TEXT stop_reason
    }
    frontier {
        TEXT request_key PK
        TEXT source
        TEXT run_id FK
        TEXT method
        TEXT url
        TEXT kind
        INTEGER page_no
        BLOB body
        TEXT status
        INTEGER attempts
        INTEGER max_attempts
        TEXT next_attempt_at
        TEXT last_error
        TEXT created_at
        TEXT updated_at
    }
```

- WAL, khoá ngoại bật; chỉ mục `idx_frontier_ready (source, status, next_attempt_at)`.
- `claim_next` dùng một câu `UPDATE ... RETURNING` nên claim là nguyên tử.
- Không gửi HTTP bên trong transaction.

Vòng đời một dòng frontier:

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    E["enqueue · khóa mới"] --> P["pending"]
    P --> C["claim_next · đến hạn"] --> I["in_progress"]
    I --> D["mark_done<br/>Đã lưu dữ liệu"]
    I --> R["Thử lại hoặc trả về hàng đợi"]
    I --> F["mark_failed<br/>Hết lượt thử"]
    D --> X["done"]
    R --> Y["pending"]
    F --> Z["dead"]
```

Ba trường hợp đưa yêu cầu đang xử lý về `pending` gồm `mark_failed` khi còn lượt
(chờ 60, 120, 240 giây), `release` khi mất kết nối với dịch vụ Windows (không tính lượt)
và `recover_stale` sau khi lượt chạy bị ngắt. Đầu lượt mới, `reset_done` đưa các
trang `LISTING` và `API_PAGE` từ `done` hoặc `dead` về `pending` để tìm tin mới.

Ý nghĩa: **trang chi tiết đã `done` không bao giờ tải lại** (dedup qua các ngày); trang listing được đặt lại mỗi run để tìm tin mới.

### 3.8 Lưu trữ (`storage/`)

`Storage` protocol có hai bản: `LocalStorage` (thư mục `var/landing`, ghi nguyên tử, chặn khoá không an toàn) và `MinioStorage` (bucket `crawler-landing`).

| Loại | Khoá object |
|---|---|
| Raw (HTML hoặc JSON) | `raw/<source>/<YYYY-MM-DD>/<run_id>/<request_key>.html` |
| Extracted | `extracted/<source>/<YYYY-MM-DD>/<run_id>/<request_key>.json` |
| Manifest | `manifests/<source>/<YYYY-MM-DD>/<run_id>.json` |

- `run_id` = `<source>-<UTC yyyymmddTHHMMSSZ>-<6 hex>`.
- Raw của VietnamWorks là JSON nhưng hiện vẫn mang đuôi `.html` theo khoá chung (đã biết, chưa đổi).
- Extracted là JSON thô (payload `JobPosting` hoặc hit API). Với nguồn listing-only, mỗi trang có tin mới tạo **một mảng JSON**.

Cấu trúc manifest:

```json
{
  "run_id": "itviec-20261219T045317Z-d6d29b",
  "source": "itviec",
  "status": "INCOMPLETE",
  "stop_reason": "MAX_PAGES",
  "started_at": "...",
  "finished_at": "...",
  "counts": {"requests": 0, "pages_fetched": 0, "jobs_extracted": 0, "errors": 0},
  "frontier": {"done": 0, "pending": 0, "dead": 0},
  "raw_keys": ["raw/itviec/..."],
  "extracted_keys": ["extracted/itviec/..."]
}
```

Manifest được ghi **sau cùng**, chỉ khi các output đã lưu bền.

### 3.9 Engine (`core/engine.py`)

**Điều khiển một lượt chạy**

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    A["CLI · run"] --> B["SQLite · start_run"]
    B --> C["Khôi phục hàng đợi<br/>Đặt lại trang danh sách và thêm URL đầu"]
    C --> D["Lặp claim_next và xử lý từng yêu cầu<br/>đến khi hết việc, hết ngân sách hoặc gặp lỗi buộc dừng"]
    D --> E["SQLite · finish_run"] --> F["Ghi manifest"] --> G["Trả RunSummary"]
```

**Xử lý một yêu cầu**

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    F["Fetcher · fetch"] --> A["AgentUnavailableError<br/>release và dừng lượt"]
    F --> V["Có phản hồi<br/>validate và check_content"]
    F --> D["AccessDeniedError<br/>Đánh dấu dead và dừng lượt"]
    V --> B["BLOCKED / AUTH_REQUIRED<br/>Dừng lượt"]
    V --> O["OK<br/>Lưu phản hồi gốc"]
    V --> T["Lỗi tạm thời<br/>mark_failed"]
```

**Ghi kết quả sau khi lưu phản hồi hợp lệ**

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    P["Loại yêu cầu"] --> L["LISTING / PAGINATION<br/>discover"]
    P --> D["DETAIL<br/>extract"]
    P --> A["API_PAGE<br/>listing_records"]
    L --> Q["Thêm tin mới và trang kế<br/>vào hàng đợi"]
    D --> J["Ghi JSON chi tiết"]
    A --> M["Ghi mảng JSON tin mới"]
    Q --> X["mark_done"]
    J --> X
    M --> X
```

Quy tắc trạng thái run:

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    S["Kết quả lượt chạy"] --> C["Dừng tự nhiên, không lỗi<br/>NO_NEXT · EMPTY_PAGE<br/>LAST_PAGE · CAUGHT_UP"]
    S --> I["Chạm giới hạn hoặc còn lỗi<br/>MAX_PAGES · MAX_REQUESTS<br/>MAX_RUNTIME · NO_NEW_JOBS<br/>REPEATED_PAGE"]
    S --> F["Bị chặn hoặc lỗi nghiêm trọng<br/>BLOCKED · AUTH_REQUIRED<br/>ERROR"]
    C --> X["COMPLETE"]
    I --> Y["INCOMPLETE"]
    F --> Z["FAILED"]
```

- Dừng tự nhiên (`NO_NEXT`, `EMPTY_PAGE`, `LAST_PAGE`, `CAUGHT_UP`) chỉ thành `COMPLETE` khi run **không có lỗi**; có lỗi thì `INCOMPLETE`.
- `max_pages` chỉ đếm trang listing.
- Raw vẫn được lưu kể cả khi `SCHEMA_ERROR`, để điều tra.
- **Không bao giờ suy ra tin đã bị gỡ** từ một run `INCOMPLETE`.

### 3.10 Verify (`core/verdict.py`, `python -m crawler verify`)

Một run **đạt** khi tất cả đúng:

1. `status = COMPLETE`, **hoặc** `INCOMPLETE` với `stop_reason` là `MAX_PAGES` hoặc `NO_NEW_JOBS`;
2. `counts.errors = 0`;
3. mọi khoá trong `raw_keys` và `extracted_keys` của manifest đều tồn tại trong storage.

Mọi trường hợp khác (`BLOCKED`, `AUTH_REQUIRED`, `ERROR`, `MAX_REQUESTS`, `MAX_RUNTIME`, thiếu object) là **không đạt**. Mã thoát: `0` đạt, `1` không đạt, `2` lỗi cấu hình.

### 3.11 Khôi phục (`core/recovery.py`)

- `find_missing_outputs`: so frontier `done` với object trong storage, tìm chi tiết thiếu extracted.
- `recover_missing`: đưa các request đó về hàng đợi. Chạy bằng `python -m crawler run <source> --recover`; **chưa tự động** trong DAG. Hiện chỉ xét request `DETAIL`.

### 3.12 Điều phối Airflow (`dags/`)

#### Danh mục sáu DAG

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

#### DAG hằng ngày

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

#### DAG backfill thủ công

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

Mỗi DAG được tạo ở trạng thái tạm dừng, với `catchup=False`, `max_active_runs=1`
và `retries=0`. Thời hạn mỗi task là 1 giờ cho daily và 2 giờ cho backfill.
Bước crawl chấp nhận mã thoát 0 hoặc 1 để chuyển sang `verify_run`.

### 3.13 CLI

```text
python -m crawler run <source>
    [--fetcher auto|agent] [--storage local|minio] [--recover]
    [--env-file .env] [--profile-dir configs/sources]
    [--fixtures-dir tests/fixtures] [--landing-dir var/landing]
    → 0 COMPLETE · 1 INCOMPLETE · 2 FAILED hoặc lỗi cấu hình

python -m crawler verify <source>
    [--run-id ID] [--storage local|minio] [--env-file .env] [--landing-dir var/landing]
    → 0 đạt · 1 không đạt · 2 lỗi cấu hình

python -m crawler.agent --profile configs/live/itviec.yaml [--host 127.0.0.1] [--port 8765]
    (cần biến môi trường AGENT_TOKEN)
```

---

## 4. Luồng dữ liệu end-to-end

Ví dụ ITviec với giới hạn một trang danh sách. Đọc hai sơ đồ theo thứ tự từ trên xuống.

**1. Thu thập danh sách và chi tiết**

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    A["Worker · kiểm tra /health"] --> B["SQLite · bắt đầu lượt chạy"]
    B --> C["Tải danh sách qua Windows · POST /fetch"]
    C --> V["Crawler · kiểm tra HTML danh sách"]
    V --> M["MinIO · lưu HTML danh sách"]
    M --> L["Adapter · tìm liên kết chi tiết"]
    L --> Q["SQLite · xếp hàng các tin mới"]
    Q --> D["Tải và kiểm tra từng trang chi tiết"]
    D --> R["MinIO · lưu HTML chi tiết"]
    R --> E["Adapter · trích xuất tin"]
    E --> J["MinIO · lưu JSON đã trích xuất"]
    J --> K["SQLite · mark_done cho từng tin"]
```

**2. Kết thúc và xác minh**

```mermaid
%%{init: {"flowchart": {"curve": "step", "nodeSpacing": 42, "rankSpacing": 56}}}%%
flowchart TB
    F["SQLite · kết thúc lượt chạy<br/>INCOMPLETE / MAX_PAGES"]
    F --> G["MinIO · ghi manifest"]
    G --> V{"verify_run<br/>Kết quả hợp lệ?"}
    V -->|Có| Y["Xác minh thành công"]
    V -->|Không| N["Xác minh thất bại"]
    classDef pass fill:#dcfce7,stroke:#319567,color:#14532d
    classDef fail fill:#fee2e2,stroke:#c45656,color:#7f1d1d
    class Y pass
    class N fail
```

---

## 5. Quyết định thiết kế

| # | Quyết định | Lý do |
|---|---|---|
| D1 | **Lakehouse: giữ dữ liệu thô.** Adapter không parse lương, không đổi ngày, id là chuỗi | Xử lý sau ở lớp riêng; không mất thông tin gốc. Module chuẩn hoá lương/ngày cũ đã xoá |
| D2 | **Fail closed.** Live tắt mặc định, cần `CRAWLER_MODE=live` và `live_enabled: true` | Tránh gọi site ngoài ý muốn |
| D3 | **Không vượt chặn.** Không giả trình duyệt, không proxy, không giải challenge, không retry 401/403/429 | Tôn trọng cơ chế bảo vệ của site; bị chặn thì dừng |
| D4 | **Một tầng retry** ở fetcher (lỗi mạng) + frontier requeue giữa các run | Tránh nhân retry |
| D5 | **Agent Windows chỉ là lớp truyền tải** | Request từ WSL/Docker bị Cloudflare thử thách; Airflow, state, storage vẫn ở WSL |
| D6 | **Manifest ghi sau cùng**, verify dựa trên manifest + storage, không dựa mã thoát | Không báo thành công khi dữ liệu chưa bền |
| D7 | **`COMPLETE` cần bằng chứng trang cuối**; `NO_NEW_JOBS` là `INCOMPLETE` nhưng vẫn đạt verify | Không tuyên bố phủ đủ khi chưa chứng minh |
| D8 | **Dedup theo `request_key` và `(source, source_job_id)`**, không theo tiêu đề | Ổn định, phát hiện được xung đột |
| D9 | **Không thu thập dữ liệu liên hệ không cần** (VietnamWorks bỏ `contactName`, `emailAddress`, `userId`, `createdBy`) | Tối thiểu hoá dữ liệu cá nhân |
| D10 | **Fixture offline đã làm sạch** (bỏ token, CSRF, email, số điện thoại), test không cần mạng | Test lặp lại được, không lộ bí mật |

---

## 6. Vận hành

### 6.1 Thứ tự khởi động

1. MinIO: `docker compose up -d minio` (gốc repo WSL).
2. Agent (PowerShell Windows, từ `D:\progamming\crawler-platform`): `powershell -ExecutionPolicy Bypass -File .\scripts\run_agent_windows.ps1`, để cửa sổ mở.
3. Airflow (WSL, `infra/airflow`): `docker compose up -d`.
4. Kiểm tra: `docker compose exec airflow-worker bash -c 'curl -fsS -H "X-Agent-Token: $AGENT_TOKEN" "$AGENT_URL/health"'`.
5. Trigger DAG ở `http://localhost:8080`, đọc kết quả `verify_run`.

### 6.2 Khi đổi code

- Build lại image worker: `docker build -f infra/airflow/Dockerfile -t crawler-airflow:local .` rồi `docker compose up -d --force-recreate` trong `infra/airflow`.
- Đồng bộ sang bản ổ D cho agent (`scripts/sync_to_windows.ps1`, TASK-10).

### 6.3 Biến môi trường

| Biến | Ở đâu | Ghi chú |
|---|---|---|
| `CRAWLER_MODE` | `.env`, override worker | `fixture` hoặc `live` |
| `SQLITE_DB_PATH` | worker: `/opt/airflow/state/crawler.db` | mount `var/state` |
| `MINIO_ENDPOINT` | host `localhost:19000`; worker `minio:9000` | |
| `MINIO_BUCKET`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `MINIO_SECURE` | `.env` | |
| `AGENT_URL` | worker: `http://host.docker.internal:8765` | |
| `AGENT_TOKEN` | `.env` **và** `.env.windows` (cùng giá trị) | ≥ 16 ký tự, không commit |

### 6.4 Xử lý sự cố

| Triệu chứng | Nguyên nhân thường gặp | Cách xử lý |
|---|---|---|
| `check_agent` đỏ | Agent win chưa chạy, sai token | Bật agent; kiểm tra `AGENT_TOKEN` hai bên giống nhau; tạo lại worker |
| `service "airflow-worker" is not running` | Chạy `docker compose` ở gốc repo | Chạy trong `infra/airflow` |
| Script `.ps1` "not digitally signed" | Chạy từ `\\wsl.localhost\...` | Chạy từ ổ D với `-ExecutionPolicy Bypass` |
| `SSLError` ở `.venv-win` trong thư mục WSL | Venv nằm trên ổ mạng | Dùng `.venv-win` ở ổ D |
| Run `FAILED` / `BLOCKED` | Site chặn | Dừng nguồn đó; **không** tìm cách vượt |
| `verify_run` đỏ dù crawl xanh | Có lỗi trong run hoặc thiếu object | Xem manifest; chạy `--recover` nếu thiếu extracted |
| Run rất nhanh, ít tin | Dedup bỏ qua tin đã `done` | Bình thường |

---

## 7. Kiểm thử

- `python -m pytest -q` từ gốc repo với `.venv`: **429 passed, 1 skipped** (DagBag bỏ qua khi không có Airflow trong venv).
- `tests/unit/`: logic từng thành phần, mỗi adapter có test seed/discover/extract/normalize/check_content và một lần chạy engine với fixture.
- `tests/fixtures/<source>/`: trang đã rút gọn, làm sạch; `index.json` ánh xạ request sang file; `expected/<id>.json` là kết quả kỳ vọng.
- Test agent mở server loopback `127.0.0.1` với upstream giả; **không test nào gọi Internet**.

