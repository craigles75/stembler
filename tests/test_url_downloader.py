"""Tests for the URL downloader module.

These run against a real HTTP server on localhost rather than mocking
``requests``, so redirects, headers and streaming behave as they do in practice.
"""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest

from music_stem_separator.url_downloader import URLDownloader

AUDIO_BYTES = b"ID3" + b"\x00" * 4096


class _Handler(BaseHTTPRequestHandler):
    """Small routing handler; records every request on the server object."""

    def log_message(self, *args):  # silence test output
        pass

    def _send(self, status, headers=None, body=b""):
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _audio(self, content_type="audio/mpeg", body=AUDIO_BYTES, length=True):
        headers = {"Content-Type": content_type}
        if length:
            headers["Content-Length"] = str(len(body))
        self._send(200, headers, body)

    def _route(self):
        self.server.requests.append((self.command, self.path))
        path = urlparse(self.path).path

        if path.startswith("/no-head/") and self.command == "HEAD":
            self._send(405)
        elif path == "/redirect-ok":
            self._send(302, {"Location": "/music/target.mp3"})
        elif path == "/redirect-internal.mp3":
            self._send(302, {"Location": "/internal/secret.mp3"})
        elif path == "/redirect-loop.mp3":
            self._send(302, {"Location": "/redirect-loop.mp3"})
        elif path == "/page.mp3":
            self._audio(content_type="text/html; charset=utf-8", body=b"<html></html>")
        elif path == "/stream/flac":
            self._audio(content_type="audio/flac")
        elif path == "/stream/unknown":
            self._audio(content_type="application/json", body=b"{}")
        elif path == "/big/declared.mp3":
            self._audio(body=b"\x00" * (200 * 1024))
        elif path == "/big/undeclared.mp3":
            self._audio(body=b"\x00" * (200 * 1024), length=False)
        elif path == "/missing.mp3":
            self._send(404)
        else:
            self._audio()

    do_GET = _route
    do_HEAD = _route


@pytest.fixture
def server():
    """A local HTTP server; yields (base_url, recorded_requests)."""
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.requests = []
    thread = threading.Thread(
        target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", httpd.requests
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture
def downloader():
    """Downloader allowed to talk to the localhost test server."""
    return URLDownloader(timeout=5, max_retries=0, allow_private_hosts=True)


class TestURLValidation:
    """URL validation and the SSRF guard."""

    def test_is_valid_url_accepts_http_and_https(self):
        downloader = URLDownloader()
        assert downloader.is_valid_url("https://example.com/a.mp3")
        assert downloader.is_valid_url("http://example.com/a.mp3")

    def test_is_valid_url_rejects_other_schemes(self):
        downloader = URLDownloader()
        assert not downloader.is_valid_url("ftp://example.com/a.mp3")
        assert not downloader.is_valid_url("file:///etc/passwd")
        assert not downloader.is_valid_url("not a url")

    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1/a.mp3",
            "http://10.0.0.5/a.mp3",
            "http://192.168.1.1/a.mp3",
            "http://169.254.169.254/latest/meta-data",
            "http://[::1]/a.mp3",
        ],
    )
    def test_is_safe_url_blocks_non_public_addresses(self, url):
        assert URLDownloader().is_safe_url(url) is False

    def test_is_safe_url_allows_private_hosts_when_enabled(self):
        downloader = URLDownloader(allow_private_hosts=True)
        assert downloader.is_safe_url("http://127.0.0.1/a.mp3") is True

    def test_download_refuses_private_host_by_default(self, server, tmp_path):
        base, requests_seen = server
        result = URLDownloader(timeout=5, max_retries=0).download_file(
            f"{base}/music/song.mp3", str(tmp_path)
        )

        assert result["success"] is False
        assert "non-public" in result["error"]
        assert requests_seen == []

    def test_wma_is_not_treated_as_supported_audio(self):
        """.wma cannot be separated, so it must not be accepted for download."""
        downloader = URLDownloader()
        assert downloader.is_audio_url("https://example.com/song.mp3") is True
        assert downloader.has_audio_extension("https://example.com/song.wma") is False


class TestDownloadFile:
    """Downloading through the full request path."""

    def test_download_names_file_after_url(self, server, downloader, tmp_path):
        """Regression: every download used to be saved as downloaded_audio.*"""
        base, _ = server
        result = downloader.download_file(
            f"{base}/music/My%20Song.mp3?token=abc", str(tmp_path)
        )

        assert result["success"] is True
        assert result["filename"] == "My Song.mp3"
        assert Path(result["file_path"]).read_bytes() == AUDIO_BYTES

    def test_download_two_urls_do_not_collide(self, server, downloader, tmp_path):
        base, _ = server
        first = downloader.download_file(f"{base}/a/first.mp3", str(tmp_path))
        second = downloader.download_file(f"{base}/a/second.mp3", str(tmp_path))

        assert first["file_path"] != second["file_path"]

    def test_download_filename_is_sanitised(self, server, downloader, tmp_path):
        base, _ = server
        result = downloader.download_file(
            f"{base}/music/..%2F..%2Fevil.mp3", str(tmp_path)
        )

        assert result["success"] is True
        assert Path(result["file_path"]).parent == tmp_path

    def test_download_works_when_server_rejects_head(
        self, server, downloader, tmp_path
    ):
        """Regression: a 405 on HEAD used to fail an otherwise valid download."""
        base, requests_seen = server
        result = downloader.download_file(f"{base}/no-head/song.mp3", str(tmp_path))

        assert result["success"] is True
        assert [method for method, _ in requests_seen] == ["GET"]

    def test_download_follows_safe_redirect(self, server, downloader, tmp_path):
        base, _ = server
        result = downloader.download_file(f"{base}/redirect-ok", str(tmp_path))

        assert result["success"] is True
        assert result["filename"] == "target.mp3"

    def test_download_checks_every_redirect_hop(
        self, server, downloader, tmp_path, monkeypatch
    ):
        """Regression: a public URL could redirect to an internal address."""
        base, requests_seen = server
        monkeypatch.setattr(
            downloader, "is_safe_url", lambda url: "/internal/" not in url
        )

        result = downloader.download_file(
            f"{base}/redirect-internal.mp3", str(tmp_path)
        )

        assert result["success"] is False
        assert "non-public" in result["error"]
        assert all("/internal/" not in path for _, path in requests_seen)

    def test_download_stops_on_redirect_loop(self, server, downloader, tmp_path):
        base, _ = server
        result = downloader.download_file(f"{base}/redirect-loop.mp3", str(tmp_path))

        assert result["success"] is False
        assert "redirect" in result["error"].lower()

    def test_download_rejects_html_served_at_audio_url(
        self, server, downloader, tmp_path
    ):
        base, _ = server
        result = downloader.download_file(f"{base}/page.mp3", str(tmp_path))

        assert result["success"] is False
        assert "audio" in result["error"].lower()
        assert list(tmp_path.iterdir()) == []

    def test_download_uses_content_type_when_url_has_no_extension(
        self, server, downloader, tmp_path
    ):
        base, _ = server
        result = downloader.download_file(f"{base}/stream/flac", str(tmp_path))

        assert result["success"] is True
        assert result["filename"].endswith(".flac")

    def test_download_rejects_non_audio_content(self, server, downloader, tmp_path):
        base, _ = server
        result = downloader.download_file(f"{base}/stream/unknown", str(tmp_path))

        assert result["success"] is False
        assert "audio" in result["error"].lower()

    def test_download_reports_http_error(self, server, downloader, tmp_path):
        base, _ = server
        result = downloader.download_file(f"{base}/missing.mp3", str(tmp_path))

        assert result["success"] is False
        assert "404" in result["error"]

    def test_download_rejects_declared_oversize(self, server, tmp_path):
        base, _ = server
        downloader = URLDownloader(
            timeout=5, max_retries=0, max_file_size_mb=0.1, allow_private_hosts=True
        )
        result = downloader.download_file(f"{base}/big/declared.mp3", str(tmp_path))

        assert result["success"] is False
        assert "too large" in result["error"].lower()
        assert list(tmp_path.iterdir()) == []

    def test_download_aborts_undeclared_oversize(self, server, tmp_path):
        base, _ = server
        downloader = URLDownloader(
            timeout=5, max_retries=0, max_file_size_mb=0.1, allow_private_hosts=True
        )
        result = downloader.download_file(f"{base}/big/undeclared.mp3", str(tmp_path))

        assert result["success"] is False
        assert "size limit" in result["error"].lower()
        assert list(tmp_path.iterdir()) == []


class TestGetFileInfo:
    """Remote file inspection."""

    def test_get_file_info(self, server, downloader):
        base, _ = server
        info = downloader.get_file_info(f"{base}/music/song.mp3")

        assert info["valid"] is True
        assert info["file_size"] == len(AUDIO_BYTES)
        assert info["is_audio"] is True

    def test_get_file_info_falls_back_when_head_rejected(self, server, downloader):
        base, _ = server
        info = downloader.get_file_info(f"{base}/no-head/song.mp3")

        assert info["valid"] is True
        assert info["file_size"] == len(AUDIO_BYTES)

    def test_get_file_info_blocks_private_host(self, server):
        base, requests_seen = server
        info = URLDownloader(timeout=5, max_retries=0).get_file_info(
            f"{base}/music/song.mp3"
        )

        assert info["valid"] is False
        assert requests_seen == []
