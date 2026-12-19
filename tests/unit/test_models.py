"""Offline unit tests for shared data contracts.

Kiểm thử offline cho các hợp đồng dữ liệu dùng chung.
"""

import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from crawler.models import (
    AccessPolicy,
    ChangeType,
    CrawlRun,
    Discovery,
    FetchRequest,
    FetchResult,
    JDCompleteness,
    JDSource,
    JobLocation,
    JobRecord,
    RawJob,
    RequestKind,
    RunStatus,
    SalaryBasis,
    SalaryCurrency,
    SalaryPeriod,
    SalaryStatus,
    SourceProfile,
    StopReason,
    ValidationResult,
    ValidationVerdict,
)


# Fixed timestamps make tests reproducible.
# Timestamp cố định giúp tái lập kết quả kiểm thử.
NOW = datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc)


def make_request(**changes: object) -> FetchRequest:
    """Create an offline request fixture.
    Tạo request mẫu offline.
    """
    return replace(
        FetchRequest("itviec", "https://example.com/jobs", RequestKind.LISTING),
        **changes,
    )


def make_result(**changes: object) -> FetchResult:
    """Create a successful response fixture.
    Tạo response thành công mẫu.
    """
    return replace(
        FetchResult(
            run_id="test-run",
            source="itviec",
            url="https://example.com/jobs",
            method="GET",
            status_code=200,
            headers={"Content-Type": "text/html"},
            body=b"<html>Sample</html>",
            elapsed_s=0.35,
            fetched_at=NOW,
        ),
        **changes,
    )


def make_job(**changes: object) -> JobRecord:
    """Create a normalized record fixture.
    Tạo bản ghi chuẩn hóa mẫu.
    """
    return replace(
        JobRecord(
            source="itviec",
            source_job_id="0039",
            canonical_url="https://example.com/job-0039",
            title="Data Engineer",
            run_id="test-run",
            fetched_at=NOW,
            raw_key="raw/job-0039.html.gz",
            jd_source=JDSource.JSON_LD,
            jd_completeness=JDCompleteness.SCHEMA_PRESENT,
            salary_status=SalaryStatus.UNSPECIFIED,
        ),
        **changes,
    )


class TestFetchRequest(unittest.TestCase):
    """Cover request defaults, identity and POST.
    Kiểm tra mặc định, định danh và POST.
    """

    def test_creation(self) -> None:
        request = make_request(page_no=1)
        self.assertEqual(request.source, "itviec")
        self.assertEqual(request.url, "https://example.com/jobs")
        self.assertEqual(request.kind, RequestKind.LISTING)
        self.assertEqual(request.page_no, 1)

    def test_defaults(self) -> None:
        request = make_request()
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.headers, {})
        self.assertIsNone(request.body)
        self.assertIsNone(request.page_no)

    def test_post(self) -> None:
        request = make_request(
            source="vietnamworks",
            method="POST",
            body=b'{"page": 0}',
            kind=RequestKind.API_PAGE,
            page_no=0,
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.page_no, 0)
        self.assertEqual(request.body, b'{"page": 0}')
        self.assertEqual(request.headers["Content-Type"], "application/json")

    def test_independent_headers(self) -> None:
        first, second = make_request(), make_request()
        first.headers["Accept"] = "text/html"
        self.assertEqual(second.headers, {})
        self.assertIsNot(first.headers, second.headers)

    def test_kind_values(self) -> None:
        self.assertEqual(
            [kind.value for kind in RequestKind],
            ["LISTING", "PAGINATION", "DETAIL", "API_PAGE"],
        )

    def test_invalid_request(self) -> None:
        # Subtests cover several invalid inputs without pytest dependencies.
        # Subtest bao phủ nhiều đầu vào sai mà không cần dependency pytest.
        for fields in (
            {"source": ""},
            {"url": ""},
            {"method": "DELETE"},
            {"body": "not bytes"},
            {"page_no": -1},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                make_request(**fields)


class TestFetchResult(unittest.TestCase):
    """Cover response metadata and transport failures.
    Kiểm tra metadata response và lỗi transport.
    """

    def test_success(self) -> None:
        result = make_result()
        self.assertEqual(result.run_id, "test-run")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.elapsed_s, 0.35)
        self.assertEqual(result.headers, {"Content-Type": "text/html"})

    def test_timeout(self) -> None:
        result = make_result(
            status_code=None, headers={}, body=b"", error="Read timeout"
        )
        self.assertIsNone(result.status_code)
        self.assertEqual(result.error, "Read timeout")
        self.assertEqual(result.body, b"")
        self.assertEqual(result.headers, {})

    def test_status_codes(self) -> None:
        for code in (200, 403, 404, 429, 500, 503):
            with self.subTest(code=code):
                self.assertEqual(make_result(status_code=code).status_code, code)

    def test_raw_body(self) -> None:
        # Invalid UTF-8 must survive without decoding.
        # Byte UTF-8 không hợp lệ phải được giữ nguyên.
        raw = b"\x00\xff<html>Sample</html>"
        self.assertEqual(make_result(body=raw).body, raw)

    def test_timestamp(self) -> None:
        result = make_result()
        self.assertEqual(result.fetched_at, NOW)
        self.assertEqual(result.fetched_at.utcoffset(), timedelta(0))

    def test_default_error(self) -> None:
        self.assertIsNone(make_result().error)

    def test_invalid_fetch_metadata(self) -> None:
        for fields in (
            {"fetched_at": datetime(2026, 12, 16)},
            {"elapsed_s": -1},
            {"elapsed_s": float("inf")},
            {"body": "not bytes"},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                make_result(**fields)


class TestDiscovery(unittest.TestCase):
    """Cover GET and POST pagination.
    Kiểm tra phân trang GET và POST.
    """

    def test_defaults(self) -> None:
        result = Discovery()
        self.assertEqual(result.detail_urls, [])
        self.assertIsNone(result.next_page)
        self.assertIsNone(result.stop_reason)

    def test_independent_lists(self) -> None:
        first, second = Discovery(), Discovery()
        first.detail_urls.append("https://example.com/job")
        self.assertEqual(second.detail_urls, [])

    def test_get_next_page(self) -> None:
        request = make_request(kind=RequestKind.PAGINATION, page_no=2)
        result = Discovery(next_page=request)
        self.assertIs(result.next_page, request)
        self.assertEqual(result.next_page.page_no, 2)

    def test_post_next_page(self) -> None:
        request = make_request(
            kind=RequestKind.API_PAGE, method="POST",
            body=b'{"page": 1}', page_no=1,
        )
        result = Discovery(next_page=request)
        self.assertEqual(result.next_page.body, b'{"page": 1}')
        self.assertEqual(result.detail_urls, [])

    def test_stop_reason_is_not_run_status(self) -> None:
        result = Discovery(stop_reason=StopReason.MAX_PAGES)
        self.assertIsNone(result.next_page)
        self.assertEqual(result.stop_reason, StopReason.MAX_PAGES)


class TestJobModels(unittest.TestCase):
    """Cover raw payload, identity and normalization contracts.
    Kiểm tra payload gốc, định danh và hợp đồng chuẩn hóa.
    """

    def test_raw_job_preserves_payload(self) -> None:
        raw = RawJob(
            source="itviec", run_id="test-run", fetched_at=NOW,
            raw_key="raw/example", jd_source=JDSource.JSON_LD,
            payload={"identifier": "0039", "salary": {"currency": "USD"}},
            source_job_id="0039",
        )
        self.assertEqual(raw.source_job_id, "0039")
        self.assertEqual(raw.payload["salary"], {"currency": "USD"})

    def test_id_and_missing_company(self) -> None:
        job = make_job()
        self.assertEqual(job.source_job_id, "0039")
        self.assertIsNone(job.company_name)
        self.assertIsNone(job.change_type)

    def test_invalid_id(self) -> None:
        for value in ("", " ", 39):
            with self.subTest(value=value), self.assertRaises(ValueError):
                make_job(source_job_id=value)

    def test_upper_only_salary(self) -> None:
        job = make_job(
            salary_status=SalaryStatus.DISCLOSED,
            salary_max=Decimal("1250"),
            salary_currency=SalaryCurrency.USD,
            salary_basis=SalaryBasis.NET,
        )
        self.assertIsNone(job.salary_min)
        self.assertEqual(job.salary_max, Decimal("1250"))

    def test_annual_salary_unchanged(self) -> None:
        job = make_job(
            salary_status=SalaryStatus.DISCLOSED,
            salary_min=Decimal("240000000"),
            salary_period=SalaryPeriod.YEAR,
        )
        self.assertEqual(job.salary_min, Decimal("240000000"))
        self.assertEqual(job.salary_period, SalaryPeriod.YEAR)

    def test_invalid_amounts(self) -> None:
        for value in (
            Decimal("0"), Decimal("-1"), Decimal("NaN"),
            Decimal("Infinity"), 123.5,
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                make_job(salary_min=value)

    def test_inverted_salary_bounds(self) -> None:
        with self.assertRaises(ValueError):
            make_job(salary_min=Decimal("200"), salary_max=Decimal("100"))

    def test_hidden_salary(self) -> None:
        job = make_job(
            salary_status=SalaryStatus.HIDDEN, salary_raw="0"
        )
        self.assertIsNone(job.salary_min)
        self.assertIsNone(job.salary_currency)
        with self.assertRaises(ValueError):
            make_job(salary_status=SalaryStatus.HIDDEN, salary_max=Decimal("1"))

    def test_multi_location(self) -> None:
        job = make_job(locations=[
            JobLocation(city="Ha Noi"), JobLocation(city="Hai Phong")
        ])
        self.assertEqual(len(job.locations), 2)
        self.assertEqual(job.locations[1].city, "Hai Phong")

    def test_independent_mutable_fields(self) -> None:
        first, second = make_job(), make_job()
        first.locations.append(JobLocation(city="Ha Noi"))
        first.warnings.append("SAMPLE")
        first.dates_raw["valid_through"] = "2026-12-16"
        self.assertEqual(second.locations, [])
        self.assertEqual(second.warnings, [])
        self.assertEqual(second.dates_raw, {})

    def test_date_only_precision(self) -> None:
        job = make_job(valid_through=date(2026, 12, 16))
        self.assertIs(type(job.valid_through), date)

    def test_naive_job_date_rejected(self) -> None:
        with self.assertRaises(ValueError):
            make_job(valid_through=datetime(2026, 12, 16))

    def test_experience_no_requirement(self) -> None:
        job = make_job(experience_no_requirement=True)
        self.assertIsNone(job.experience_months)
        self.assertTrue(job.experience_no_requirement)
        with self.assertRaises(ValueError):
            make_job(experience_no_requirement=True, experience_months=0)

    def test_vietnamworks_partial_jd(self) -> None:
        job = make_job(
            source="vietnamworks",
            jd_source=JDSource.SEARCH_API,
            jd_completeness=JDCompleteness.PARTIAL,
            employment_types_raw=["1"],
        )
        self.assertEqual(job.jd_completeness, JDCompleteness.PARTIAL)
        self.assertEqual(job.employment_types_raw, ["1"])
        self.assertEqual(job.employment_types, [])

    def test_registry_change_type(self) -> None:
        job = make_job(change_type=ChangeType.NEW)
        self.assertEqual(job.change_type, ChangeType.NEW)


class TestRunAndConfiguration(unittest.TestCase):
    """Cover run metadata and safe configuration defaults.
    Kiểm tra metadata run và cấu hình mặc định an toàn.
    """

    def test_run_defaults(self) -> None:
        run = CrawlRun("test-run", "itviec", date(2026, 12, 16), NOW)
        self.assertEqual(run.status, RunStatus.RUNNING)
        self.assertEqual(run.jobs_seen, 0)
        self.assertIsNone(run.finished_at)

    def test_invalid_finish_time(self) -> None:
        with self.assertRaises(ValueError):
            CrawlRun(
                "test-run", "itviec", date(2026, 12, 16), NOW,
                finished_at=NOW - timedelta(seconds=1),
            )

    def test_configuration_defaults(self) -> None:
        profile = SourceProfile("itviec", "https://example.com")
        self.assertFalse(profile.policy.live_enabled)
        self.assertEqual(profile.http.connect_timeout_seconds, 10)
        self.assertEqual(profile.http.read_timeout_seconds, 20)
        self.assertEqual(profile.http.request_delay_seconds, 3)
        self.assertEqual(profile.budget.max_pages, 40)

    def test_independent_nested_profiles(self) -> None:
        first = SourceProfile("a", "https://example.com")
        second = SourceProfile("b", "https://example.org")
        first.policy.allowed_domains.append("example.com")
        first.options["page"] = 1
        self.assertEqual(second.policy.allowed_domains, [])
        self.assertEqual(second.options, {})

    def test_explicit_access_policy(self) -> None:
        profile = SourceProfile(
            "itviec", "https://example.com",
            policy=AccessPolicy(allowed_domains=["example.com"]),
        )
        self.assertFalse(profile.policy.live_enabled)

    def test_validation_result(self) -> None:
        result = ValidationResult(ValidationVerdict.BLOCKED, "HTTP 403")
        self.assertEqual(result.verdict, ValidationVerdict.BLOCKED)
        self.assertEqual(result.reason, "HTTP 403")
        self.assertEqual(result.warnings, [])
