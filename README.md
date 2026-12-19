# Crawler Platform

Nền tảng thu thập dữ liệu tuyển dụng nhiều nguồn, đưa vào **Data Lakehouse**.
Nguồn đầu tiên là **ITviec**; MVP gồm ITviec, VietnamWorks, Saramin, JobOKO.
(TopCV, NodeFlair, LinkedIn nằm ngoài MVP.)

> **Dành cho cả người và AI agent.** Người mới đọc theo thứ tự: mục 1 → 2 → 3 → 6.
> Agent phải đọc thêm [`AGENT.md`](AGENT.md) (quy tắc làm việc và coding) và mục 8 bên dưới
> trước khi sửa code.

---

## 1. Dự án làm gì

Crawler tải trang tuyển dụng, **giữ nguyên dữ liệu thô** (HTML và JSON gốc) trong
một landing zone, rồi để các bước xử lý sau làm sạch, chuẩn hoá. Đây là tinh thần
**lakehouse: lưu thô trước, xử lý sau**, nên crawler cố ý *không* đoán, không đổi tiền
tệ, không parse chữ lương, không suy diễn ngày không có múi giờ.

Một lần chạy (run) làm tuần tự:

```
seed URL ─► frontier (hàng đợi SQLite) ─► fetcher ─► validator ─► adapter.check_content
                 ▲                                                   │
                 │            ┌──────────── trang listing ───────────┤
                 │            ▼                                      │
                 └── adapter.discover: URL tin + trang kế            │
                                                                     ▼
                                                      trang chi tiết: adapter.extract
                                                                     │
                       landing zone:  raw/…html   extracted/…json ◄──┘
```

## 2. Trạng thái hiện tại

Đã có engine, fixture ITviec, SQLite, MinIO và DAG Airflow. Lần thử bằng
`airflow dags test` qua Windows agent đã ghi 21 file raw và 20 file extracted.
Xem [báo cáo TASK-02](docs/TASK-02-review-for-Claude.md). Cần kiểm chứng DAG
ba task qua scheduler và Celery worker chính trước khi bật lịch.

| Nguồn | Adapter và dữ liệu kiểm thử | Trạng thái |
|---|---|---|
| ITviec | JSON-LD và HTML | Có fixture và profile live riêng |
| Saramin | Next.js và JobPosting JSON-LD | Fixture 1 trang, live tối đa 5 trang |
| VietnamWorks | POST search API, JD một phần | Fixture 2 trang; **live tắt** (HTTP 403, xem mục 3d) |
| JobOKO | HTML và JobPosting JSON-LD | Fixture 3 trang, live tối đa 5 trang |

## 3. Cài đặt và chạy test

Môi trường: Ubuntu WSL, Python 3.12+.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock.txt
python -m pip install -e ".[dev]"
cp .env.example .env        # chỉ cần khi chạy thật; test offline không đọc .env
```

```bash
python -m pytest -q                 # toàn bộ test offline
python -m pytest tests/unit -q      # chỉ unit test
```

Test mặc định **không** cần internet, `.env`, MinIO hay Airflow.

## 3b. Chạy một lần crawl

```bash
python -m crawler run itviec                       # fixture, ghi vào var/landing
python -m crawler run itviec --storage minio       # ghi vào bucket MinIO trong .env
python -m crawler run itviec --recover             # dò file thiếu và đưa về hàng chờ trước
```

Mã thoát: `0` = COMPLETE, `1` = INCOMPLETE, `2` = FAILED hoặc lỗi cấu hình. Chế độ
`CRAWLER_MODE=live` chỉ chạy khi `live_enabled: true` trong yaml của nguồn, ngược lại lệnh từ chối.
Trạng thái nằm ở `SQLITE_DB_PATH` (mặc định `var/state/crawler.db`): xoá file này để chạy lại
từ đầu (tin chi tiết đã `done` sẽ không được tải lại).

## Chạy live trên Windows

Trong lần kiểm tra trước, ITviec trả HTTP 403 cho Python trong WSL/Docker và
HTTP 200 cho Python trên Windows. Chưa rõ nguyên nhân. Với lệnh dưới đây,
Python trên Windows chạy toàn bộ crawler, SQLite nằm trên ổ Windows và MinIO
chạy trong Docker bên WSL. Không cần bật Airflow cho lần chạy này.

1. Trong WSL, từ gốc repo đã cấu hình MinIO, chạy
   `docker compose up -d minio`.
2. Trong PowerShell, mở gốc repo qua `\\wsl$\...` hoặc bản sao trên Windows.
   Cần Python 3.12+ và lệnh `py -3`. Tạo file cấu hình nếu chưa có.

   ```powershell
   if (!(Test-Path .env.windows)) { Copy-Item .env.windows.example .env.windows }
   ```

3. Điền `MINIO_ACCESS_KEY` và `MINIO_SECRET_KEY` từ `.env` của repo vào
   `.env.windows`. Giữ `CRAWLER_MODE=live`, `MINIO_ENDPOINT=localhost:19000` và
   `SQLITE_DB_PATH=C:/crawler-state/crawler.db`. Không đặt SQLite trên share
   WSL. Biến môi trường có sẵn trong PowerShell được ưu tiên hơn file nên
   kiểm tra các giá trị trùng tên trước khi chạy. Không commit file chứa khóa.
4. Chạy một lần trong PowerShell.

   ```powershell
   .\scripts\run_live_windows.ps1
   $LASTEXITCODE
   ```

Script tạo `.venv-win` và cài package khi cần. Nếu thiếu `lxml`, crawler dùng
`html.parser` của Python. Profile `configs/live/itviec.yaml` giới hạn **5 trang
listing, 100 request**, cách nhau ít nhất 3 giây, tối đa 3 lần thử cho lỗi tạm
thời. Profile mặc định `configs/sources/itviec.yaml` vẫn tắt live.

Mở [MinIO Console](http://localhost:19001), chọn bucket `crawler-landing`,
đối chiếu `run_id` với manifest trong `manifests/itviec/`. Xem HTML ở
`raw/itviec/` và JSON ở `extracted/itviec/`. Nếu còn trang tiếp theo, kết quả
`INCOMPLETE / MAX_PAGES` (mã 1) vẫn có thể có dữ liệu. Mã 0 là `COMPLETE`,
mã 2 là lỗi cấu hình hoặc `FAILED`. **Gặp HTTP 403 thì dừng**, không thử lại
hay đổi header để vượt chặn.

## 3c. Chạy live với Airflow (fetch agent trên Windows)

ITviec chạy lúc 01:00 giờ Việt Nam. DAG `crawl_itviec_daily` có
`max_active_runs=1`, `catchup=False`, `retries=0`. Giữ DAG ở trạng thái pause
khi chưa sẵn sàng chạy hằng ngày. CLI mặc định vẫn chạy fixture.

```text
Docker/WSL                                       Windows
check_agent ── GET /health ────────────────────► 127.0.0.1:8765
crawl_itviec ─► Engine ─► AgentFetcher ────────► POST /fetch
                  │         ◄── JSON + base64 ── RequestsFetcher ─► ITviec
                  ├─ SQLite (var/state/crawler.db)
                  └─ MinIO (raw, extracted, manifests)
```

Trong luồng này, chỉ Windows gửi request tới ITviec. Hai bên cần cùng bản
`configs/live/itviec.yaml` với `live_enabled: true`, tối đa 5 trang listing,
100 request, cách nhau 3 giây, tối đa 3 lần thử. Profile mặc định vẫn tắt live.
Chỉ `RequestsFetcher` retry. Gặp 401, 403 hoặc 429 từ nguồn thì dừng.

**Chuẩn bị một lần.** Từ thư mục gốc trên Windows, dùng PowerShell với Python
3.12+ và môi trường `.venv-win` đã cài package. Nếu chưa có, chạy hai lệnh đầu.
Chỉ sao chép file mẫu nếu chưa có `.env.windows`.

```powershell
py -3 -m venv .venv-win
.\.venv-win\Scripts\python.exe -m pip install -e .
if (!(Test-Path .env.windows)) { Copy-Item .env.windows.example .env.windows }
py -3 -c "import secrets; print(secrets.token_hex(32))"
```

Đặt cùng giá trị vừa tạo cho `AGENT_TOKEN` trong `.env.windows` và `.env` ở
gốc repo bên WSL. Agent chỉ đọc token, không cần khoá MinIO. Không commit
secret, không in token vào log. Chỉ bind loopback, không mở cổng 8765 ra LAN
hay Internet. HTTP nội bộ không mã hoá token.

## Chạy live 4 nguồn

Chỉ thực hiện sau khi được duyệt. Cần có bản sao Windows với `.venv-win`
đã cài dependencies, token khớp hai bên như mục 3c, MinIO và Airflow đã
khởi tạo, worker ghi được `var/state`. Giữ các DAG ở trạng thái Paused khi
chuẩn bị. DAG mới mặc định pause, Airflow giữ trạng thái của DAG đã tồn tại.

| DAG | Giờ Việt Nam | Domain | Trang | Request tối đa |
|---|---|---|---:|---:|
| `crawl_itviec_daily` | 01:00 | itviec.com | 5 | 100 |
| `crawl_saramin_daily` | 01:30 | saramin.vn | 5 | 100 |
| `crawl_joboko_daily` | 02:00 | vn.joboko.com | 5 | 100 |

Ba profile trên có `max_runtime_seconds: 3600` và `stop_after_old_pages: 2`.
Trước khi đưa URL chi tiết vào hàng đợi, engine tra khóa request trong
SQLite. Một trang cũ phải có ít nhất một URL chi tiết và tất cả đều đã
`done`. Chỉ cần một URL mới, `pending`, `in_progress` hoặc `dead` thì bộ đếm
về 0. Trang không có URL chi tiết dùng lý do dừng của adapter.

Hai trang cũ liên tiếp dẫn đến `CAUGHT_UP`. Run sạch, hết việc chờ sẽ
`COMPLETE` và qua verify nếu đủ object. Đây là điểm dừng của lượt cập nhật,
không chứng minh đã duyệt toàn bộ nguồn. Quy tắc giả định tin mới ở đầu
danh sách. Tin ghim hoặc đăng lại có thể che tin mới ở sâu hơn.

Lần đầu chưa có lịch sử, engine đi tiếp đến khi adapter dừng hoặc chạm
ngân sách. Giới hạn 100 request tính cả listing và detail nên có thể
chạm `MAX_REQUESTS` trước khi tải hết chi tiết. Mặc định
`budget.stop_after_old_pages: 0` tắt quy tắc. `API_PAGE` không áp dụng.

Mỗi profile live có delay 3 giây và fetcher riêng. Agent dùng chung một
khóa nên chỉ có một request tới nguồn tại một thời điểm. Agent từ chối
ID trùng hoặc domain chồng lấn khi khởi động. URL phải khớp duy nhất một
profile. Profile có `enabled: false` bị bỏ qua: CLI `run` thoát mã 2, agent từ
chối nạp, script agent không truyền, DAG không được tạo. CLI nhận nhiều lần `--profile`. Với một profile, health có cả
`source` và `sources`. Mọi profile trong `configs/sources/` vẫn tắt live.

1. **Đồng bộ bản Windows.** Dừng agent cũ nếu đang chạy. Trong PowerShell,
   thay hai đường dẫn ví dụ bằng đường dẫn thực. Chạy script từ bản WSL.
   **Kiểm tra đích trước khi chạy.** Robocopy `/MIR` xóa tệp dư trong
   `src` và `configs` ở đích. Script cũng chép `scripts`, `pyproject.toml`
   và `README.md`, bỏ qua môi trường, dữ liệu và Git, rồi chạy
   `pip install --no-deps -e .` trong `.venv-win` của bản Windows.

   ```powershell
   $wslRoot = '\\wsl.localhost\Ubuntu\home\<user>\projects\crawler-platform'
   $winRoot = 'D:\progamming\crawler-platform'
   powershell -ExecutionPolicy Bypass -File "$wslRoot\scripts\sync_to_windows.ps1" -Destination $winRoot
   ```

2. **Mở agent** trong cùng PowerShell sau khi sync thành công. Phải chạy từ
   ổ Windows cục bộ, tránh đường dẫn `\\wsl.localhost\...`. Giữ cửa sổ mở.

   ```powershell
   Set-Location $winRoot
   powershell -ExecutionPolicy Bypass -File .\scripts\run_agent_windows.ps1
   ```

3. **Build lại image và tạo lại worker.** Trong WSL từ gốc repo, với
   stack đã chạy, dùng cùng shell cho các bước tiếp theo.

   ```bash
   docker build -f infra/airflow/Dockerfile -t crawler-airflow:local .
   export AIRFLOW_IMAGE_NAME=crawler-airflow:local
   export AIRFLOW_PROJ_DIR="$PWD"
   export AIRFLOW_UID="$(id -u)"
   cd infra/airflow
   docker compose up -d --no-deps --force-recreate airflow-worker
   ```

4. **Kiểm tra health từ worker.** Dừng nếu thiếu nguồn hoặc xác thực lỗi.

   ```bash
   docker compose exec airflow-worker sh -c 'curl -fsS --connect-timeout 3 --max-time 10 -H "X-Agent-Token: $AGENT_TOKEN" "$AGENT_URL/health"'
   ```

   Kết quả mong đợi là
   `{"status":"ok","sources":["itviec","joboko","saramin"]}`. Nếu health không
   có `sources`, đó là agent cũ: dừng nó (Ctrl+C) và chạy lại script mục 2.

5. **Trigger từng DAG trong Airflow UI.** Chỉ mở DAG đang thử sau khi
   được duyệt, tránh khung giờ chạy tự động và kiểm tra không có run đang
   chờ trước khi bấm Trigger. Thử Saramin, JobOKO lần lượt.
   ITviec có thể kiểm tra riêng theo cùng quy trình. Đọc log `check_agent`,
   `crawl_<nguồn>` và `verify_run` của đúng run. Đối chiếu run ID với
   manifest MinIO, số trang, số tin và lỗi. Chỉ chuyển sang nguồn tiếp
   theo sau khi xác nhận kết quả. Pause lại nếu chưa duyệt chạy hằng ngày.
   Dừng khi gặp `BLOCKED`, `AUTH_REQUIRED` hoặc verify thất bại. Không retry
   401, 403 hay 429.
   Mẫu qua verify vẫn có thể là `INCOMPLETE`, không suy ra tin đã bị gỡ.

## 3d. Chuyển sang agent đa nguồn, VietnamWorks và Fernet

**Một agent duy nhất ở cổng 8765.** Agent thử ở cổng khác (8766) đã bị bỏ.
Chuyển như sau, khi không có DAG nào đang chạy:

1. Trong PowerShell Windows, dừng mọi agent cũ bằng Ctrl+C hoặc
   `Get-NetTCPConnection -State Listen | Where-Object LocalPort -in 8765,8766`
   rồi `Stop-Process -Id <OwningProcess>`.
2. Đồng bộ (mục "Chạy live 4 nguồn", bước 1) và chạy
   `powershell -ExecutionPolicy Bypass -File .\scripts\run_agent_windows.ps1`.
   Script chỉ nạp các profile trong `configs/live/` không có `enabled: false`
   và in `Skipping disabled profile ...` cho phần còn lại.
3. Từ worker, health phải liệt kê `itviec`, `joboko`, `saramin`. `check_agent`
   báo lỗi rõ ràng nếu gặp agent cũ không có danh sách `sources`.

**VietnamWorks bị tắt live.** Ngày 19/12/2026 API tìm kiếm trả HTTP 403 cho
request thường. Quy tắc là dừng, không thử body, header hay token khác.
`configs/live/vietnamworks.yaml` có `enabled: false` nên không có agent route
và không có DAG. Adapter, fixture và test offline vẫn giữ. Chỉ bật lại
(`enabled: true`, đồng bộ, khởi động lại agent, build lại image) khi site cho
phép truy cập.

**Fernet.** Compose cảnh báo `FERNET_KEY` trống: Airflow không mã hóa
Connections và Variables trong Postgres. Dự án không lưu bí mật ở đó, nhưng
trước khi vận hành dài hạn hãy đặt khóa trong `infra/airflow/.env`:
`FERNET_KEY=<chuỗi base64 32 byte>` (sinh bằng
`python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())'`)
rồi tạo lại các container Airflow.

**State thử nghiệm.** `var/state/agent-trial-20261219-0543.db` là bằng chứng
của lượt thử ngày 19/12, không DAG nào dùng. Lần chạy đầu của Saramin và
JobOKO trên state chính sẽ tải lại các tin đã thấy dưới `run_id` mới; đó là
bình thường vì raw của mỗi run là bất biến.

## Backfill một lần

Dùng `backfill_itviec`, `backfill_saramin` hoặc `backfill_joboko` để lấy các
tin cũ nguồn còn hiển thị. Các DAG này không có lịch và tạm dừng khi tạo.
Profile `configs/backfill/` giữ domain và delay 3 giây của nguồn, giới hạn
30 trang, 650 request và 5400 giây. `stop_after_old_pages: 0` cho phép đi
qua trang toàn tin cũ. SQLite vẫn bỏ qua chi tiết đã `done`. Với ITviec,
25 trang và 500 tin tương ứng khoảng 525 request, dự kiến 30–40 phút.
Mỗi task có timeout 2 giờ. VietnamWorks không có backfill.

1. Kiểm tra Windows agent đang chạy và health từ worker có `itviec` như
   hướng dẫn bên trên. Worker cần image mới chứa `configs/backfill/` và
   lệnh `status`. Chạy lệnh Docker bên dưới từ `infra/airflow/` trong WSL.
2. Chọn lúc xa lịch daily bắt đầu lúc 01:00 giờ Việt Nam. Nên bắt đầu
   sau 03:00 và trước 22:00. Xác nhận daily cùng nguồn không chạy và
   không có run đang chờ. Khi được duyệt, mở `backfill_itviec` trong
   Airflow UI, bỏ pause nếu cần và bấm **Trigger** đúng một lần.
3. Đọc log theo thứ tự `guard` → `check_agent` → `crawl_itviec` →
   `verify_run`. Nếu guard báo daily đang chạy, hãy đợi. Ghi lại
   `run_id` của crawler, `stop_reason` và số lỗi trong log crawl.
   **Gặp HTTP 401, 403 hoặc 429 thì dừng, không retry, không vượt chặn**,
   kể cả khi còn việc chờ.
4. Sau khi run kết thúc, xem hàng đợi SQLite của nguồn trên worker.

   ```bash
   docker compose exec airflow-worker python -m crawler status itviec
   ```

   Lệnh chỉ đọc, hiển thị `pending`, `in_progress`, `done`, `dead` theo
   loại request trên toàn nguồn. Nếu còn `pending` và không bị chặn,
   đợi hết thời gian chờ retry rồi trigger lại một lần trong khung giờ
   an toàn. Không chạy chồng khi còn `in_progress`. Kiểm tra riêng các
   dòng `dead` vì chúng không tự trở thành việc chờ.
5. Khi `pending` và `in_progress` đều bằng 0, đối chiếu log `verify_run`
   và xác nhận manifest cuối bằng ID crawler vừa ghi lại.

   ```bash
   docker compose exec airflow-worker python -m crawler verify itviec --storage minio --env-file /dev/null --run-id RUN_ID
   ```

   Hàng đợi trống và verify đạt xác nhận các object đã liệt kê. Nếu dừng
   do `MAX_PAGES` hoặc `NO_NEW_JOBS` thì chưa có bằng chứng đã hết tin.
   Với Saramin và JobOKO, thay `itviec` trong tên DAG và lệnh bằng mã nguồn.

## Kiểm tra manifest và chất lượng mẫu

Từ gốc repo với môi trường Python đã cài package, dùng hai lệnh chỉ đọc sau.
Thay `RUN_ID` bằng ID của crawler in trong log task `crawl_itviec`.

```bash
python -m crawler verify itviec --storage minio --run-id RUN_ID --env-file .env
python scripts/check_sample_quality.py --storage minio --run-id RUN_ID --env-file .env
```

- Cả hai mặc định dùng `--storage local --landing-dir var/landing`. Với
  `--storage minio`, cấu hình lấy từ `--env-file` (mặc định `.env`) và biến
  môi trường. Hai lệnh không tạo bucket, sửa dữ liệu hay gọi website nguồn.
- Bỏ `--run-id` thì `verify` chọn run bắt đầu gần nhất trong **ngày UTC hôm
  nay**. Script chất lượng chọn run mới nhất trên mọi ngày, mặc định ITviec,
  có thể đổi bằng `--source`. ID cụ thể tìm được cả run của ngày trước.
- `verify` in một dòng. Mã 0 khi run kết thúc tự nhiên với `COMPLETE` hoặc
  dừng lấy mẫu ở `INCOMPLETE / MAX_PAGES` hoặc `INCOMPLETE / NO_NEW_JOBS`.
  Mọi trường hợp đều cần
  `counts.errors` bằng 0, không còn `frontier.pending` hoặc `frontier.in_progress`
  và đủ object trong `raw_keys`, `extracted_keys`. Mã 1 khi kiểm tra thất bại,
  mã 2 khi sai cấu hình, sai nguồn hoặc không tìm thấy run. Mã thoát của
  `crawler run` giữ nguyên. Mẫu đạt vẫn giữ trạng thái `INCOMPLETE` và không
  được dùng để kết luận tin đã bị gỡ.
- Script chất lượng đếm số bản ghi, số lần lặp sau lần đầu của mỗi
  `source_job_id` và số trường thiếu, null, chuỗi, mảng hoặc object rỗng.
  Bảng tách ID nguồn khỏi `identifier` trong payload. Không chuẩn hoá lương,
  ngày hay nội dung. Mã 1 khi không đọc được mẫu. Giữ SQLite hiện có vì
  dedup có thể khiến run sau có ít hoặc không có bản ghi mới.

## Bật lịch chạy hằng ngày

Khi không có ID mới (`NO_NEW_JOBS`), run giữ trạng thái `INCOMPLETE`.
Mẫu vẫn qua `verify` nếu không có lỗi, không còn request chờ hoặc đang xử lý
và đủ mọi object trong manifest. Không dùng bất kỳ run `INCOMPLETE` nào
để kết luận tin đã bị gỡ.

Giữ `crawl_itviec_daily` ở trạng thái **Paused** trong lúc chuẩn bị. Chỉ thực
hiện các bước vận hành sau khi được phê duyệt. Đồng bộ code và profile giữa
Windows và WSL, giữ riêng file môi trường từng bên.

1. Trong WSL, từ gốc repo, build image chứa CLI mới.

   ```bash
   docker build -f infra/airflow/Dockerfile -t crawler-airflow:local .
   export AIRFLOW_IMAGE_NAME=crawler-airflow:local
   export AIRFLOW_PROJ_DIR="$PWD"
   export AIRFLOW_UID="$(id -u)"
   ```

2. Đặt cùng `AGENT_TOKEN` trong `.env` gốc WSL và `.env.windows` bên Windows.
   Kiểm tra cấu hình MinIO và quyền ghi của worker vào `var/state`. Chạy
   `docker compose up -d minio` từ gốc repo WSL.
3. Trong PowerShell ở gốc bản sao Windows, chạy
   `.\scripts\run_agent_windows.ps1`. Giữ agent trên loopback và cửa sổ mở.
4. Trong cùng shell WSL ở bước 1, chạy các lệnh dưới. Chỉ dùng
   `docker compose up airflow-init` trước khi khởi động nếu cài Airflow lần đầu.

   ```bash
   cd infra/airflow
   docker compose up -d
   docker compose up -d --no-deps --force-recreate airflow-worker
   docker compose exec airflow-worker python -m crawler verify --help
   ```

5. Giữ DAG ở trạng thái **Paused**. Sau khi được duyệt chạy thử live,
   thực hiện đúng một lần kiểm thử thủ công trên worker chính.

   ```bash
   docker compose exec airflow-worker airflow dags test crawl_itviec_daily
   ```

   Kiểm tra cả ba task, đối chiếu ID của crawler với manifest trên
   [MinIO](http://localhost:19001) và chạy bảng chất lượng cho cùng ID.
   Lệnh này thực hiện crawl thật trong worker, chưa kiểm chứng scheduler.
6. Chỉ khi kiểm thử đạt và có phê duyệt chạy lịch, mở
   [Airflow](http://localhost:8080), chọn `crawl_itviec_daily` và **Unpause**.
   Theo dõi run đầu do scheduler tạo và Celery worker nhận. Kiểm tra ba task
   cùng manifest của run mới. Không bấm Trigger thêm nếu đã có run chờ.
   Lịch chạy lúc 01:00 giờ Việt Nam. Giữ Windows agent hoạt động vào giờ
   chạy. Để dừng các lần chạy mới, **Pause** DAG và kiểm tra riêng run đang chạy.

| Task | Khi task thất bại |
|---|---|
| `check_agent` | Kiểm tra token, kết nối và danh sách nguồn của agent. |
| `crawl_itviec` | Kiểm tra cấu hình, SQLite, MinIO, lỗi agent hoặc thiếu run ID. |
| `verify_run` | Xem lý do trong log, manifest và các object của đúng run. |

`crawl_itviec` chuyển mã 0 hoặc 1 sang bước kiểm tra và gửi ID qua XCom.
Mọi mã khác làm task thất bại. `verify_run` không chọn nhầm run khác khi qua
nửa đêm UTC. Khi agent mất kết nối, request trở về `pending` và run kết thúc
`FAILED / ERROR`. **Gặp BLOCKED thì dừng crawl, không thử lại hay vượt chặn.**
Không mở cổng agent ra LAN để xử lý lỗi kết nối.

## 4. Bản đồ mã nguồn

```
src/crawler/
├── cli.py              Lệnh run, status và verify
├── models.py            Các "hợp đồng" dữ liệu dùng chung (dataclass, enum)
├── config.py            Đọc YAML của nguồn + biến môi trường, kiểm tra chặt
├── core/
│   ├── identity.py      request_key: định danh duy nhất của một request
│   ├── validator.py     Phân loại HTTP response thành verdict
│   ├── engine.py        Điều phối một lần chạy (Engine.run)
│   ├── verdict.py       Kiểm tra manifest và object của mẫu
│   ├── manifest.py      Ghi manifest JSON của một lần chạy
│   └── recovery.py      Phát hiện và sửa chỗ sổ `done` nhưng thiếu file
├── fetchers/
│   ├── base.py          Giao diện Fetcher + các lỗi
│   ├── fixture.py       Fetcher offline: đọc HTML từ tests/fixtures
│   └── http.py          Fetcher thật (Requests): policy, rate limit, retry
├── sources/
│   ├── base.py          Giao diện SourceAdapter (Protocol) + lỗi
│   ├── itviec.py        Adapter ITviec
│   ├── joboko.py        Adapter JobOKO
│   ├── saramin.py       Adapter Saramin
│   ├── vietnamworks.py  Adapter VietnamWorks
│   └── registry.py      Tra adapter theo tên nguồn
├── normalize/
│   ├── url.py           Chuẩn hoá URL (canonical) và kiểm tra domain
│   └── jsonld.py        Trích khối JSON-LD từ HTML
├── state/
│   ├── db.py            Kết nối SQLite, schema, bảng runs
│   └── frontier.py      Hàng đợi request bền vững, dedup, retry, recovery
└── storage/
    ├── base.py          Giao diện Storage (put/get/exists/list)
    ├── local.py         Lưu vào thư mục, ghi nguyên tử
    ├── minio.py         Lưu vào MinIO/S3 (client được truyền vào, test bằng client giả)
    └── keys.py          Quy ước đặt tên key của landing zone
configs/sources/itviec.yaml   Cấu hình nguồn ITviec
configs/sources/vietnamworks.yaml  Cấu hình POST VietnamWorks (tắt live)
configs/sources/joboko.yaml   Cấu hình nguồn JobOKO (tắt live)
configs/sources/saramin.yaml  Cấu hình nguồn Saramin (tắt live)
configs/backfill/             Profile lấy tin cũ cho ba nguồn đang bật
dags/                         DAG Airflow hằng ngày và backfill thủ công
infra/airflow/                Dockerfile và compose override cho Airflow
tests/unit/                   Unit test, mỗi component một file test_*.py
tests/fixtures/itviec/        HTML ITviec đã rút gọn và làm sạch (xem mục 7)
```

Quy tắc ranh giới: **core không biết nguồn cụ thể** (selector, URL, phân trang, lương
của từng nguồn nằm ở adapter hoặc profile). **Adapter chỉ nhận nội dung đã tải và trả
dữ liệu**, không gọi HTTP, DB hay storage. Chi tiết trong [`AGENT.md`](AGENT.md).

> Lưu ý nhỏ: `src/crawler/normalize/identity.py` là bản trùng của `core/identity.py`
> (xem mục 9). Code mới dùng `crawler.core.identity`.

## 5. Từng thành phần

### 5.1 `models.py`: hợp đồng dữ liệu
Gồm: `FetchRequest`, `FetchResult`, `Discovery`, `ValidationResult`, `RawJob`, `JobRecord`,
`JobLocation`, `CrawlRun`, `SourceProfile` (kèm `AccessPolicy`, `HttpConfig`, `CrawlBudget`,
`UrlNormalizeConfig`) và các enum `RequestKind`, `ValidationVerdict`, `StopReason`,
`RunStatus`, `SalaryStatus`, `JDSource`, `JDCompleteness`. Giá trị vắng mặt là `None`,
không phải số 0 hay chuỗi rỗng. Mọi thời điểm đều có múi giờ.

### 5.2 `config.py`: cấu hình, fail closed
- `load_source_profile(path)` đọc YAML thành `SourceProfile`. Khoá lạ → lỗi; `"false"` (chuỗi)
  cho trường bool → lỗi.
- `load_settings(env)` đọc biến môi trường (mode, SQLite, MinIO); secret không in ra `repr`.
- **`live_enabled` mặc định `False`**: không có cấu hình rõ ràng thì không crawl thật.

### 5.3 `core/identity.py` và `normalize/url.py`: danh tính request
`request_key = sha256(method + URL canonical + sha256(body))`. Header **không** tham gia.
`canonicalize_url` bỏ fragment, bỏ tham số tracking (cấu hình qua `drop_params`), chuẩn
hoá chữ hoa/thường. Nhờ vậy cùng một trang qua hai link khác nhau chỉ được tải một lần.
`is_allowed_url` kiểm tra domain được phép.

### 5.4 Fetcher (`fetchers/`)
- `Fetcher` (Protocol): `fetch(request, run_id) -> FetchResult`. Mã HTTP lỗi là *kết quả*,
  không phải exception.
- `FixtureFetcher`: tra `tests/fixtures/<nguồn>/index.json` theo `request_key`; chặn path
  traversal; thiếu fixture → `FixtureNotFoundError`.
- `RequestsFetcher`: kiểm tra policy trước khi gọi mạng (`AccessDeniedError`), giãn cách
  request (`request_delay_seconds`), **không tự theo redirect**. **Đây là tầng retry duy
  nhất**: chỉ thử lại timeout, lỗi kết nối và 5xx (chờ 2, 4, 8 giây, tối đa `max_attempts`).
  Không thử lại 401, 403, 404, 429.

### 5.5 `core/validator.py`
`validate_response(result)` chỉ **gán nhãn**: `OK`, `BLOCKED` (403/429), `AUTH_REQUIRED`
(401), `NOT_FOUND`, `EMPTY`, `TRANSIENT` (không có response, ví dụ timeout), `HTTP_ERROR`,
`SCHEMA_ERROR`. Việc làm gì tiếp theo là của engine.

### 5.6 `sources/base.py` và `sources/itviec.py`: adapter
Giao diện `SourceAdapter` có 5 phương thức:
`seed_requests`, `check_content`, `discover`, `extract` (→ `list[RawJob]`), `normalize`
(→ `JobRecord`). Lỗi: `AdapterError`, `ParseError`, `NormalizationError`.

ITviec cụ thể:
- Trang listing có JSON-LD `ItemList` (20 tin); trang chi tiết có đúng một `JobPosting`.
- **ID tin lấy từ đuôi số của URL** (`...-0109` → `"0109"`), giữ là **chuỗi** vì có số 0 đứng
  đầu. Trường `identifier` trong JSON-LD luôn rỗng, JobPosting cũng không có `url`.
- `extract` giữ **nguyên cả khối JobPosting** trong payload.
- `normalize` chép thô sang `JobRecord`: lương giữ chữ gốc (`salary_raw`, `currency_raw`,
  `period_raw`), ngày giữ chữ gốc trong `dates_raw`, kinh nghiệm giữ chữ (object thì lưu
  JSON), mỗi địa điểm là một `JobLocation` giữ nguyên object gốc trong `raw`.
- Trạng thái lương tối thiểu: "You'll love it" → `UNSPECIFIED`, "Let's discuss" →
  `NEGOTIABLE`, còn lại có chữ → `DISCLOSED`.
- Tham số tracking mặc định cần bỏ: `lab_feature`, `track_action`, `click_source`,
  `source`, `query` (đang đặt trong `itviec.py`, chưa nằm trong yaml).

`sources/registry.py`: `get_adapter("itviec")`; thêm nguồn mới bằng `register(...)`.

### 5.7 `normalize/jsonld.py`
`extract_jsonld(html)` trả `JsonLdExtraction(objects, warnings)`; khối hỏng chỉ sinh cảnh báo
(`INVALID_JSONLD_BLOCK`, `UNEXPECTED_JSONLD_VALUE`), không làm sập. Kèm `find_typed` và
`select_by_url`.

### 5.8 `state/`: SQLite
- `db.py`: `connect` (WAL, foreign keys), `init_schema`, `start_run`, `finish_run`. Hai bảng:
  `runs` và `frontier`.
- `frontier.py` (`Frontier`): mỗi request là một dòng, khoá chính là `request_key`.
  - `enqueue`: không thêm trùng, kể cả request đã `done` hay `dead`.
  - `claim_next`: lấy và đánh dấu `in_progress` trong **một** lệnh SQL.
  - `mark_done`, `mark_failed(retryable)`: thử lại sau 60, 120, 240 giây; quá `max_attempts`
    hoặc lỗi vĩnh viễn → `dead`.
  - `recover_stale`: sau sập, `in_progress` → `pending`.
  - `reset_done` đặt lại listing đầu run. Khi bật ngưỡng trang cũ,
    `enqueue_page` chỉ mở lại trang kế khi engine cần đi tiếp.
- Thời gian luôn được **truyền vào** (không gọi giờ hệ thống bên trong) nên test không phải chờ.

### 5.9 `storage/`
`MinioStorage(client, bucket)` có cùng giao diện; `from_settings(settings)` dựng client từ
`.env`, `ensure_bucket()` tạo bucket nếu thiếu. Key sai bị từ chối trước khi gọi mạng; key
không tồn tại ném `KeyError` giống `LocalStorage`.

**MinIO local (Docker):** `compose.yaml` có service `minio` dùng image
`cgr.dev/chainguard/minio:latest` (MinIO bản mã nguồn mở đã bị lưu trữ và ngừng đăng image
miễn phí trên Docker Hub/Quay từ 10/2025, nên image này chỉ dành cho môi trường phát triển).
Cổng máy chủ là `19000` (API) và `19001` (console) vì `9000/9001` có thể bị Jupyter kernel
chiếm; `.env` dùng `MINIO_ENDPOINT=localhost:19000`. Chạy: `docker compose up -d minio`.
`Storage` (Protocol) với `put/get/exists/list`. `LocalStorage(root)` ghi nguyên tử (file
tạm rồi đổi tên), từ chối key rỗng, tuyệt đối, có `..` hoặc `\`. Quy ước key (`keys.py`):

```
raw/<nguồn>/<YYYY-MM-DD>/<run_id>/<request_key>.html
extracted/<nguồn>/<YYYY-MM-DD>/<run_id>/<request_key>.json
manifests/<nguồn>/<YYYY-MM-DD>/<run_id>.json
```

### 5.10 `core/manifest.py` và `core/recovery.py`
- **Manifest:** engine ghi một file JSON ở cuối mỗi run, *sau khi* mọi raw/extracted đã
  ghi xong: `run_id`, nguồn, `status`, `stop_reason`, giờ, số liệu, số dòng hàng đợi theo
  trạng thái, danh sách key raw và extracted của chính run đó. Bên dùng sau chỉ nên tin run có
  `status = COMPLETE`; run `INCOMPLETE` **không** được dùng để suy ra tin đã bị gỡ.
- **Recovery:** `find_missing_outputs` tìm các dòng `done` mà raw (listing) hoặc raw + extracted
  (chi tiết) không còn trong storage; `recover_missing` đặt chúng về `pending` để run sau tải
  lại. Chỉ sửa sổ sách, không gọi mạng. Chưa được engine gọi tự động.

### 5.11 `core/engine.py`: điều phối một run
`Engine(profile, adapter, fetcher, conn, frontier, storage, now).run(run_id)`:
1. Ghi run; `recover_stale`; đặt lại listing theo cấu hình; đưa seed vào hàng đợi.
2. Lặp: kiểm tra ngân sách (`max_runtime_seconds`, `max_requests`) → lấy request → tải →
   `validate_response` → `check_content`.
3. `BLOCKED` hoặc `AUTH_REQUIRED` → **dừng cả run**, không vượt rào. Lỗi tạm → hẹn thử lại.
   `NOT_FOUND`/`EMPTY`/`SCHEMA_ERROR` → `dead`.
4. OK: ghi raw. Listing → `discover`, đưa URL tin vào hàng đợi, đưa trang kế vào hàng đợi
   nếu chưa đạt `CAUGHT_UP` hay `max_pages` (chỉ tính trang listing). Chi tiết → `extract`, ghi JSON thô.
   Với `API_PAGE` và hook `listing_records`, engine lưu các tin mới của trang
   vào một mảng JSON theo request key trước khi đánh dấu xong. Trong một run,
   cùng nguồn và ID chỉ ghi một lần. URL xung đột gây lỗi cho cả trang.
5. Kết thúc: ghi `runs`, rồi ghi manifest. `RunStatus`: `COMPLETE` (hết hàng, không lỗi, không còn gì chờ), `INCOMPLETE`
   (vượt ngân sách, bị chặn, có lỗi hoặc còn hẹn thử lại), `FAILED` (policy từ chối hoặc
   exception). Trang sai cấu trúc vẫn được **giữ raw** để debug khi nguồn đổi giao diện.

## 6. Quyết định thiết kế quan trọng

- **Lakehouse, thô nhất, tiện nhất:** lương giữ chữ, không parse chữ lương, không đổi tiền tệ;
  `salary_min/max` chưa dùng. Làm sạch để bước sau.
- **Fail closed:** `live_enabled=False`, URL ngoài `allowed_domains` bị chặn trước khi gọi mạng.
- **Không vượt rào:** không giả trình duyệt, không xoay proxy, không giải CAPTCHA. Bị 403 là dừng.
- **Một tầng retry** cho lỗi mạng: chỉ fetcher. Frontier chỉ hẹn lại request đã thất bại hẳn.
- **ID nguồn là chuỗi**, giữ số 0 đứng đầu.
- **Adapter thuần:** không I/O. Engine quyết định lưu và dừng.
- **Giao diện là `Protocol`**, không dùng kế thừa; class cho fetcher/adapter/dataclass, hàm
  thuần cho logic không trạng thái.

## 7. Fixture ITviec (`tests/fixtures/itviec/`)

11 trang đã **rút gọn** (chỉ giữ `<title>`, JSON-LD và link tin; mọi script khác bị bỏ nên
không còn token): 2 listing, 6 trang chi tiết thật (`1930`, `4832`, `0302`, `0109`, `0010`,
`4826`) và 3 trang **chỉnh tay** `synthetic_*` (ID 9001 "Up to 1250 USD NET", 9002
"Let's discuss", 9003 không có JSON-LD), đánh dấu `"synthetic": true` trong `index.json`.
`expected/<id>.json` là đáp án sơ bộ lấy từ chính JSON-LD của trang. Nó chỉ để đối chiếu bằng
mắt với trang thật, **không phải nguồn đúng độc lập**. Fixture chỉ phủ 6 trong 40 tin của hai
trang listing nên một run đầy đủ trên fixture luôn là `INCOMPLETE`.

> HTML thô trong `scratch/` chứa `csrf-token` và `api_key`. **Không bao giờ commit `scratch/`.**
> Git đã bỏ qua `scratch/`.

### Fixture Saramin (`tests/fixtures/saramin/`)

Từ gốc repo WSL với `.venv` đã kích hoạt, kiểm tra adapter và chạy lại
fixture bằng SQLite tạm. Các biến MinIO chỉ phục vụ kiểm tra cấu hình.
Lệnh dùng local storage, không cần MinIO hoặc file môi trường.

```bash
python -m pytest tests/unit/test_saramin_adapter.py -q
sample_dir=$(mktemp -d)
CRAWLER_MODE=fixture SQLITE_DB_PATH="$sample_dir/state.db" \
  MINIO_ENDPOINT=localhost:19000 MINIO_BUCKET=offline \
  python -m crawler run saramin --storage local --env-file /dev/null \
  --landing-dir "$sample_dir/landing"
```

Listing có hai khai báo JSON-LD là `Organization` và `WebSite`. Adapter lấy
15 `detail_url` việc làm từ khối Next.js chứa `meta`, bỏ qua các khối khác.
Fixture chỉ giữ tiêu đề, thanh phân trang và dữ liệu tối thiểu ở dạng JSON
không thực thi. Có 5 trang detail nên run mới trích xuất 5 tin và báo 10 lỗi
thiếu fixture. Ngân sách một trang cho kết quả `INCOMPLETE / MAX_PAGES` (mã 1).

Mẫu ghi `current_page=1`, `last_page=5`, `per_page=15` và `total=63`. Adapter
dừng khi `current_page >= last_page` hoặc không có ID mới trong run. Nếu còn
trang, adapter giữ các bộ lọc và đề xuất trang kế theo `options.page_param`
trong `configs/sources/saramin.yaml`. Giá trị mặc định `page` cho URL dự kiến
`/viec-lam/tim-kiem?page=2`. **Cần người dùng xác nhận tên tham số trong
trình duyệt** vì nút Next không có `href`. Profile fixture vẫn tắt live.

ID là chuỗi số cuối slug `/viec-lam/…-<id>`. Adapter bỏ `src` và `medium`,
giữ nguyên JobPosting trong payload, giữ chữ lương và ngày gốc. Mẫu gồm
lương công khai và `Negotiable`. Trường hợp thiếu JobPosting được mô phỏng
trong test vì cả 15 detail gốc đều có JobPosting.

Chỉ cần chạy `python scripts/build_saramin_fixtures.py` khi muốn tạo lại
fixture từ `scratch/saramin-src/`. Thư mục này chứa
`saramin_listing_requests.html`, `saramin_jobposting.json` và 15 cặp
`<id>.html`, `<id>.meta.json`. Script lấy dữ liệu từ HTML và metadata,
không dùng API. Kiểm tra lại dữ liệu nhạy cảm trước khi đưa fixture vào Git.

### Fixture JobOKO (`tests/fixtures/joboko/`)

Chạy `python -m pytest tests/unit/test_joboko_adapter.py -q` để kiểm tra
adapter và engine với SQLite tạm và local storage. Profile offline dùng
`https://vn.joboko.com/jobs?ind=124&p=1`, chỉ cho phép `vn.joboko.com`,
delay 3 giây, tối đa 3 trang và 40 request. Tham số phân trang là `p`.
Adapter giữ nguyên JobPosting, dừng khi không có ID mới trong run.

Ba listing chứa 30 tin. Fixture chỉ giữ 6 detail nên engine ghi 24 lỗi
thiếu fixture. Trang 3 có liên kết sang trang 4 nên kết quả dự kiến là
`INCOMPLETE / MAX_PAGES`. Chưa xác định trang cuối.

Chỉ chạy `python scripts/build_joboko_fixtures.py` khi cần tạo lại fixture
từ `scratch/joboko-src/` với `joboko_page_1.html` đến `joboko_page_3.html`
và 20 cặp `<id>.html`, `<id>.meta.json`. Xem tiêu chí chọn mẫu trong
[biên bản TASK-07](docs/TASK-07-review-for-Claude.md).

### Fixture VietnamWorks (`tests/fixtures/vietnamworks/`)

Chạy `python -m pytest tests/unit/test_vietnamworks_adapter.py -q`.
Profile `configs/sources/vietnamworks.yaml` tắt live, chỉ cho phép
`ms.vietnamworks.com`, delay 3 giây, tối đa 2 trang và 4 request.
POST search bắt đầu ở trang 0. Body nằm trong `options.search_body`.
Khi đọc lại POST từ frontier, engine khôi phục `Content-Type` JSON.
Adapter không gửi request chi tiết. Mỗi hit giữ payload gốc, JD một phần,
lương và ngày thô. `approvedOn` và `onlineOn` giữ riêng trong `dates_raw`.

Hai trang đầu chứa 7 tin sau khi rút gọn, kết thúc `INCOMPLETE / MAX_PAGES`.
Test riêng cho trang 10 dừng khi `page + 1 >= nbPages` và trang 11 dừng
khi mảng rỗng. Cả hai lượt này đạt `COMPLETE` trong phạm vi test.

Chạy `python scripts/build_vietnamworks_fixtures.py` khi có mẫu gốc đã duyệt
trên WSL. Thay đổi body sẽ đổi request key, cần đồng bộ lại fixture và dùng
SQLite riêng khi đổi truy vấn. Danh sách 111 trường cần xác minh trước khi
dùng live. Xem [bàn giao TASK-08](docs/TASK-08-review-for-Claude.md).

### Mẫu trang chủ TASK-05

Lệnh `python scripts/probe_sources.py --fetch-front` gửi request thật. Lượt
TASK-05 đã hoàn tất. Không chạy lại nếu chưa được duyệt. Chế độ này đọc
`var/probe/*.json` của TASK-03 để bỏ qua trang chủ đã ghi nhận `Disallow: /`.
Không tải lại robots.txt, không retry, không theo redirect. Mỗi host trong
danh sách cố định (`www.vietnamworks.com`, `saramin.vn`, `joboko.com`) nhận
tối đa một GET, cách nhau ít nhất 5 giây.

Bảng kết quả chỉ in ra terminal. HTTP 200 vẫn mang nhãn `OPEN` theo TASK-03.
Nếu body hoặc header có dấu hiệu challenge, script bỏ qua mẫu. Chỉ body 200
không có dấu hiệu này được lưu ở `scratch/samples/<host>-<UTC timestamp>.html`.
Không đưa HTML thô vào Git. Phản hồi 200 không cấp quyền crawl.
