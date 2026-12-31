"""API integration tests — exercise the real FastAPI pipeline via TestClient."""
import asyncio
import contextlib
import logging
import os
import socket
import tempfile
import threading
import time

import pytest

from terravault.api import UPLOAD_CHUNK_SIZE_BYTES


def assert_private_scan_logs(caplog, canary, upload_paths):
    """Check every terravault log record, DEBUG included, for the canary and the
    exact temp paths /scan created. Matching the recorded paths, not '/tmp', keeps
    the check valid when the checkout itself lives under the temp directory."""
    assert upload_paths
    records = [record for record in caplog.records if record.name.startswith('terravault')]
    assert records
    for record in records:
        rendered = record.getMessage() + (record.exc_text or '')
        if record.exc_info:
            rendered += logging.Formatter().formatException(record.exc_info)
        assert canary not in rendered
        for path in upload_paths:
            assert path not in rendered
            assert os.path.basename(path) not in rendered


@pytest.fixture
def upload_paths(monkeypatch):
    """Record the temp files /scan creates."""
    from terravault import api

    created = []
    real_mkstemp = api.tempfile.mkstemp

    def recording_mkstemp(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        created.append(path)
        return fd, path

    monkeypatch.setattr(api.tempfile, 'mkstemp', recording_mkstemp)
    return created


# ---------------------------------------------------------------------------
# Health / metrics
# ---------------------------------------------------------------------------

def test_health_endpoint_returns_healthy_status(api_client):
    response = api_client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_metrics_endpoint_exposes_scan_counter_when_available(api_client):
    response = api_client.get("/metrics")

    assert response.status_code in (200, 503)
    if response.status_code == 200:
        assert "terravault_scans_total" in response.text


# ---------------------------------------------------------------------------
# Authentication — parametrized across the two failure modes
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "headers, expected_detail_fragment",
    [
        pytest.param({}, "Missing API Key", id="missing_key"),
        pytest.param({"X-API-Key": "invalid-api-key-12345"}, "Invalid API Key", id="invalid_key"),
    ],
)
def test_scan_rejects_requests_without_valid_api_key(
    api_client, vulnerable_tf, headers, expected_detail_fragment
):
    response = api_client.post(
        "/scan",
        files={"file": ("test.tf", vulnerable_tf, "text/plain")},
        headers=headers,
    )

    assert response.status_code == 403
    assert expected_detail_fragment in response.json()["detail"]


@pytest.mark.unit
@pytest.mark.parametrize(
    "stored_hash, expected_status",
    [
        pytest.param(None, 503, id="no_hash_configured"),
        pytest.param("not-a-bcrypt-hash", 403, id="malformed_hash"),
    ],
)
def test_scan_stays_closed_when_the_stored_hash_is_unusable(
    api_client, api_headers, vulnerable_tf, mock_api_settings, stored_hash, expected_status
):
    mock_api_settings.api_key_hash = stored_hash

    response = api_client.post("/scan", files={"file": ("main.tf", vulnerable_tf)}, headers=api_headers)

    assert response.status_code == expected_status


@pytest.mark.unit
def test_api_does_not_start_without_a_key_hash(api_client, mock_api_settings):
    mock_api_settings.api_key_hash = None

    with pytest.raises(RuntimeError, match="TERRAVAULT_API_KEY_HASH is not set"):
        with api_client:
            pass


@pytest.mark.unit
def test_api_starts_and_scans_while_the_database_is_unreachable(
    api_client, api_headers, vulnerable_tf, mock_api_settings, monkeypatch
):
    import asyncpg
    from terravault import api
    from terravault.infrastructure.database import DatabaseManager

    attempts = []

    async def refuse(*_args, **_kwargs):
        attempts.append("refused")
        raise ConnectionRefusedError("database is down")

    monkeypatch.setattr(asyncpg, "connect", refuse)
    mock_api_settings.database_url = "postgresql+asyncpg://nobody:none@database.invalid/none"
    monkeypatch.setattr(api, "db_manager", DatabaseManager(mock_api_settings.database_url))

    with api_client:
        startup_attempts = len(attempts)
        response = api_client.post(
            "/scan", files={"file": ("main.tf", vulnerable_tf)}, headers=api_headers
        )

    assert startup_attempts > 0
    assert len(attempts) > startup_attempts
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Scan behaviour — high/low risk on real Terraform content
# ---------------------------------------------------------------------------

def test_scan_vulnerable_file_returns_high_risk_score(api_client, api_headers, vulnerable_tf):
    response = api_client.post(
        "/scan",
        files={"file": ("vulnerable.tf", vulnerable_tf, "text/plain")},
        headers=api_headers,
    )

    assert response.status_code == 200
    data = response.json()
    assert data["score"] >= 70
    assert len(data["vulnerabilities"]) > 0


def test_scan_secure_file_returns_low_risk_score(api_client, api_headers, secure_tf):
    response = api_client.post(
        "/scan",
        files={"file": ("secure.tf", secure_tf, "text/plain")},
        headers=api_headers,
    )

    assert response.status_code == 200
    # Bound tracks the anomaly model, not the rules: the corpus-trained Isolation
    # Forest scores hardened files near 45 on the ML axis, which carries 0.4 of
    # the hybrid weight, so a secure file lands in the low 30s with zero findings.
    assert response.json()["score"] <= 35


# ---------------------------------------------------------------------------
# Upload validation — parametrized across invalid-file scenarios
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "filename, content, expected_status, expected_detail_fragment",
    [
        pytest.param("test.txt", b"not terraform", 400, "Terraform file", id="wrong_extension"),
        pytest.param("main.tf.json", b"{}", 400, "Terraform JSON is not supported", id="terraform_json"),
        pytest.param("empty.tf", b"", 400, "empty", id="empty_body"),
    ],
)
def test_scan_rejects_invalid_uploads(
    api_client, api_headers, filename, content, expected_status, expected_detail_fragment
):
    response = api_client.post(
        "/scan",
        files={"file": (filename, content, "text/plain")},
        headers=api_headers,
    )

    assert response.status_code == expected_status
    assert expected_detail_fragment.lower() in response.json()["detail"].lower()


def test_scan_stops_reading_an_oversized_upload_instead_of_buffering_it_all(
    api_client, api_headers, mock_api_settings, monkeypatch
):
    """Regression: `await file.read()` pulled the entire body into memory and
    only then compared its length to the cap, so the limit reported damage that
    had already been done. The handler must read in bounded chunks and stop one
    chunk past the cap."""
    from starlette.datastructures import UploadFile

    mock_api_settings.max_file_size_bytes = 1024
    mock_api_settings.max_file_size_mb = 0.001

    bytes_read = []
    original_read = UploadFile.read

    async def counting_read(self, size=-1):
        chunk = await original_read(self, size)
        bytes_read.append(len(chunk))
        return chunk

    monkeypatch.setattr(UploadFile, "read", counting_read)

    oversized = b"x" * (5 * 1024 * 1024)
    response = api_client.post(
        "/scan",
        files={"file": ("huge.tf", oversized, "text/plain")},
        headers=api_headers,
    )

    assert response.status_code == 413
    assert "File too large" in response.json()["detail"]

    # Bounded: the cap plus at most one read granularity, never the whole body.
    assert sum(bytes_read) <= mock_api_settings.max_file_size_bytes + UPLOAD_CHUNK_SIZE_BYTES
    assert sum(bytes_read) < len(oversized)


def test_scan_rejects_file_exceeding_configured_size_limit(
    api_client, api_headers, mock_api_settings
):
    mock_api_settings.max_file_size_bytes = 100
    mock_api_settings.max_file_size_mb = 0.0001

    response = api_client.post(
        "/scan",
        files={"file": ("large.tf", b"x" * 200, "text/plain")},
        headers=api_headers,
    )

    assert response.status_code == 413
    detail = response.json()["detail"]
    assert "File too large" in detail
    assert "0.0001MB" in detail


@pytest.mark.unit
@pytest.mark.parametrize(
    'filename, expected_name',
    [('my-infra.tf', 'my-infra.tf'), ('../../my infra.tf', 'my_infra.tf')],
)
def test_scan_returns_safe_upload_name(
    api_client, api_headers, secure_tf, caplog, upload_paths, filename, expected_name,
):
    caplog.set_level(logging.DEBUG, logger='terravault')
    response = api_client.post(
        '/scan', files={'file': (filename, secure_tf, 'text/plain')}, headers=api_headers,
    )

    assert response.status_code == 200
    assert response.json()['file'] == expected_name
    assert tempfile.gettempdir() not in response.text
    assert '/tmp' not in response.text
    assert_private_scan_logs(caplog, 'no-canary-in-a-valid-upload', upload_paths)


@pytest.mark.unit
def test_malformed_upload_keeps_content_and_paths_private(api_client, api_headers, caplog, upload_paths):
    canary = 'CANARY_SECRET_9f3b2c'
    caplog.set_level(logging.DEBUG, logger='terravault')
    response = api_client.post(
        '/scan', files={'file': ('broken.tf', f'password = "{canary}"\n@invalid', 'text/plain')},
        headers=api_headers,
    )

    assert response.status_code == 422
    assert response.json()['detail'] == (
        'Terraform parse error: the file is not valid HCL. Terraform JSON is not supported.'
    )
    for forbidden in (canary, tempfile.gettempdir(), '/tmp', 'Token('):
        assert forbidden not in response.text
    assert_private_scan_logs(caplog, canary, upload_paths)


@pytest.mark.unit
@pytest.mark.parametrize(
    'error_type, expected_detail',
    [
        ('TerraformParseError', 'Terraform parse error: the file is not valid HCL. Terraform JSON is not supported.'),
        ('FileNotFoundError', 'Scan failed: the uploaded file is unavailable'),
        ('PermissionError', 'Scan failed: the uploaded file could not be accessed'),
        ('ValueError', 'Terraform scan failed'),
        (None, 'Terraform scan failed'),
    ],
)
def test_scan_failure_uses_controlled_detail(
    api_client, api_headers, secure_tf, monkeypatch, caplog, upload_paths, error_type, expected_detail,
):
    from terravault import api

    canary = 'CANARY_SECRET_9f3b2c'
    caplog.set_level(logging.DEBUG, logger='terravault')

    def fail_scan(filepath, display_name):
        return {'score': -1, 'file': filepath, 'error': canary, 'error_type': error_type}

    monkeypatch.setattr(api.scanner, 'scan', fail_scan)
    response = api_client.post(
        '/scan', files={'file': ('failed.tf', secure_tf, 'text/plain')}, headers=api_headers,
    )

    assert response.status_code == 422
    assert response.json()['detail'] == expected_detail
    assert_private_scan_logs(caplog, canary, upload_paths)


@pytest.mark.unit
def test_unexpected_scan_exception_keeps_content_private(
    api_client, api_headers, secure_tf, monkeypatch, caplog, upload_paths,
):
    from terravault import api

    canary = 'CANARY_SECRET_9f3b2c'
    caplog.set_level(logging.DEBUG, logger='terravault')

    def fail_scan(filepath, display_name):
        raise RuntimeError(canary + filepath)

    monkeypatch.setattr(api.scanner, 'scan', fail_scan)
    response = api_client.post(
        '/scan', files={'file': ('../my infra.tf', secure_tf, 'text/plain')}, headers=api_headers,
    )

    assert response.status_code == 500
    assert response.json()['detail'] == 'Internal server error during scan'
    assert_private_scan_logs(caplog, canary, upload_paths)
    errors = [record for record in caplog.records if record.name == 'terravault.api'
              and record.levelno == logging.ERROR]
    assert any("'my_infra.tf': RuntimeError" in record.getMessage() for record in errors)


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------

def test_scan_keeps_its_limit_when_redis_is_unreachable(
    api_client, api_headers, vulnerable_tf, monkeypatch
):
    """An outage used to turn every scan into a 500."""
    from limits.storage import storage_from_string
    from limits.strategies import FixedWindowRateLimiter
    from terravault import api

    unreachable = storage_from_string("redis://127.0.0.1:1")
    monkeypatch.setattr(api.limiter, "_storage", unreachable)
    monkeypatch.setattr(api.limiter, "_limiter", FixedWindowRateLimiter(unreachable))
    monkeypatch.setattr(api.limiter, "_storage_dead", False)
    monkeypatch.setattr(api, "_use_redis", True)
    api.limiter._fallback_storage.reset()  # pylint: disable=protected-access

    statuses = [
        api_client.post(
            "/scan", files={"file": ("main.tf", vulnerable_tf)}, headers=api_headers
        ).status_code
        for _ in range(11)
    ]

    assert statuses == [200] * 10 + [429]
    rate_limiting = api_client.get("/health").json()["rate_limiting"]
    assert (rate_limiting["using_redis"], rate_limiting["using_fallback"]) == (False, True)


class StallingRedis:
    """Answers the handshake and PING at once and stalls on everything else."""

    def __init__(self, seconds, stalls):
        self.commands, self.seconds, self.stalls = [], seconds, stalls
        self.server = socket.create_server(("127.0.0.1", 0))
        self.url = f"redis://127.0.0.1:{self.server.getsockname()[1]}"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        with contextlib.suppress(OSError):
            while True:
                threading.Thread(target=self._serve, args=self.server.accept()[:1], daemon=True).start()

    def _serve(self, connection):
        replies = {b"HELLO": b"%1\r\n$5\r\nproto\r\n:3\r\n", b"PING": b"+PONG\r\n", b"CLIENT": b"+OK\r\n"}
        with contextlib.suppress(OSError), connection.makefile("rb") as stream:
            while header := stream.readline():
                words = [stream.read(int(stream.readline()[1:]) + 2)[:-2] for _ in range(int(header[1:]))]
                self.commands.append(words[0].upper())
                if words[0].upper() not in replies and self.stalls > 0:
                    self.stalls -= 1
                    time.sleep(self.seconds)
                connection.sendall(replies.get(words[0].upper(), b"-ERR stalled\r\n"))


def test_scan_stops_retrying_a_redis_that_only_answers_ping(
    api_client, api_headers, vulnerable_tf, monkeypatch
):
    """slowapi used to retry one request for as long as the stall lasted."""
    from limits.storage import storage_from_string
    from limits.strategies import FixedWindowRateLimiter
    from terravault import api

    redis = StallingRedis(seconds=1.1, stalls=4)
    storage = storage_from_string(redis.url, **api.REDIS_TIMEOUTS)
    monkeypatch.setattr(api.limiter, "_storage", storage)
    monkeypatch.setattr(api.limiter, "_limiter", FixedWindowRateLimiter(storage))
    monkeypatch.setattr(api.limiter, "_storage_dead", False)
    api.limiter._fallback_storage.reset()  # pylint: disable=protected-access

    response = api_client.post("/scan", files={"file": ("main.tf", vulnerable_tf)}, headers=api_headers)

    redis.server.close()
    assert response.status_code == 200
    assert redis.commands.count(b"EVALSHA") <= 2


def test_checking_a_wrong_key_does_not_hold_up_other_requests(mock_api_settings, monkeypatch):
    import httpx
    from terravault import api

    def slow_check(*_):
        time.sleep(0.5)
        return False

    monkeypatch.setattr(api, "verify_api_key_hash", slow_check)

    async def health_during_key_check():
        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            scan = asyncio.create_task(
                client.post("/scan", files={"file": ("main.tf", b"x")}, headers={"X-API-Key": "wrong"})
            )
            await asyncio.sleep(0.1)
            health = await client.get("/health")
            return health.status_code, scan.done(), (await scan).status_code

    assert asyncio.run(health_during_key_check()) == (200, False, 403)
