"""Tests for the input processor module."""

import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from music_stem_separator.input_processor import InputProcessor


class TestInputProcessor:
    """Test cases for the InputProcessor class."""

    def test_input_processor_initialization(self):
        """Test InputProcessor initialization."""
        processor = InputProcessor()
        assert processor is not None

    def test_determine_input_type_local_file(self):
        """Test input type detection for local files."""
        processor = InputProcessor()

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as temp_file:
            temp_path = temp_file.name

        try:
            input_type = processor.determine_input_type(temp_path)
            assert input_type == "local_file"
        finally:
            Path(temp_path).unlink()

    def test_determine_input_type_spotify_url(self):
        """Test input type detection for Spotify URLs."""
        processor = InputProcessor()

        spotify_urls = [
            "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
            "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
        ]

        for url in spotify_urls:
            input_type = processor.determine_input_type(url)
            assert input_type == "spotify_url"

    def test_determine_input_type_invalid(self):
        """Test input type detection for non-URL, non-file inputs."""
        processor = InputProcessor()

        invalid_inputs = [
            "nonexistent_file.mp3",
            "invalid_input",
            "",
        ]

        for invalid_input in invalid_inputs:
            input_type = processor.determine_input_type(invalid_input)
            assert input_type == "invalid"

    def test_determine_input_type_generic_url_routes_to_audio_url(self):
        """A generic http(s) URL is routed to audio_url; audio-ness is checked
        later during validation (which may require a network request)."""
        processor = InputProcessor()

        assert (
            processor.determine_input_type("https://example.com/watch?v=abc123")
            == "audio_url"
        )

    def test_validate_local_file_valid(self):
        """Test local file validation for valid files."""
        processor = InputProcessor()

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as temp_file:
            temp_path = temp_file.name

        try:
            result = processor.validate_local_file(temp_path)
            assert result["valid"] is True
            assert result["file_path"] == temp_path
            assert result["format"] == ".mp3"
        finally:
            Path(temp_path).unlink()

    def test_validate_local_file_nonexistent(self):
        """Test local file validation for nonexistent files."""
        processor = InputProcessor()

        result = processor.validate_local_file("nonexistent.mp3")
        assert result["valid"] is False
        assert "not found" in result["error"].lower()

    def test_validate_local_file_unsupported_format(self):
        """Test local file validation for unsupported formats."""
        processor = InputProcessor()

        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as temp_file:
            temp_path = temp_file.name

        try:
            result = processor.validate_local_file(temp_path)
            assert result["valid"] is False
            assert "unsupported format" in result["error"].lower()
        finally:
            Path(temp_path).unlink()

    def test_validate_spotify_url_valid(self):
        """Test Spotify URL validation for valid URLs."""
        processor = InputProcessor()

        valid_urls = [
            "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
            "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC?si=abc123",
        ]

        for url in valid_urls:
            result = processor.validate_spotify_url(url)
            assert result["valid"] is True
            assert result["url"] == url
            assert result["track_id"] == "4uLU6hMCjMI75M1A2tKUQC"

    def test_validate_spotify_url_invalid(self):
        """Test Spotify URL validation for invalid URLs."""
        processor = InputProcessor()

        invalid_urls = [
            "https://youtube.com/watch?v=abc123",
            "invalid_url",
            "https://open.spotify.com/playlist/abc123",
        ]

        for url in invalid_urls:
            result = processor.validate_spotify_url(url)
            assert result["valid"] is False
            assert "error" in result

    @patch("music_stem_separator.input_processor.SpotifyHandler")
    def test_process_input_local_file(self, mock_spotify_handler):
        """Test input processing for local files."""
        processor = InputProcessor()

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as temp_file:
            temp_path = temp_file.name

        try:
            result = processor.process_input(temp_path)
            assert result["success"] is True
            assert result["input_type"] == "local_file"
            assert result["audio_file"] == temp_path
        finally:
            Path(temp_path).unlink()

    @patch("music_stem_separator.input_processor.SpotifyHandler")
    def test_process_input_spotify_url(self, mock_spotify_handler_class):
        """Test input processing for Spotify URLs."""
        processor = InputProcessor()

        mock_handler = Mock()
        mock_spotify_handler_class.return_value = mock_handler
        mock_handler.download_track.return_value = {
            "success": True,
            "file_path": "/tmp/downloaded.mp3",
        }

        url = "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"
        result = processor.process_input(url, "/tmp/downloads")

        assert result["success"] is True
        assert result["input_type"] == "spotify_url"
        assert result["audio_file"] == "/tmp/downloaded.mp3"

    def test_process_input_invalid(self):
        """Test input processing for invalid inputs."""
        processor = InputProcessor()

        result = processor.process_input("invalid_input")
        assert result["success"] is False
        assert "error" in result

    def test_get_supported_formats(self):
        """Test supported formats retrieval."""
        processor = InputProcessor()
        formats = processor.get_supported_formats()

        expected_formats = [".mp3", ".wav", ".flac", ".m4a"]
        assert all(fmt in formats for fmt in expected_formats)

    def test_clean_input_path(self):
        """Test input path cleaning."""
        processor = InputProcessor()

        test_cases = [
            ("  /path/to/file.mp3  ", "/path/to/file.mp3"),
            ("'file.mp3'", "file.mp3"),
            ('"file.mp3"', "file.mp3"),
            ("file.mp3", "file.mp3"),
        ]

        for input_path, expected in test_cases:
            cleaned = processor.clean_input_path(input_path)
            assert cleaned == expected


class TestProcessInputErrors:
    """process_input should say what is actually wrong with the input."""

    def test_missing_file_reports_file_not_found(self):
        """Regression: a mistyped filename said 'Invalid or unsupported input'."""
        result = InputProcessor().process_input("nope_typo.mp3")

        assert result["success"] is False
        assert "File not found: nope_typo.mp3" in result["error"]

    def test_directory_reports_not_a_file(self, tmp_path):
        result = InputProcessor().process_input(str(tmp_path))

        assert result["success"] is False
        assert "not a file" in result["error"]

    def test_unsupported_local_format(self, tmp_path):
        text_file = tmp_path / "notes.txt"
        text_file.write_text("hello")

        result = InputProcessor().process_input(str(text_file))

        assert result["success"] is False
        assert "Unsupported format" in result["error"]

    def test_spotify_album_link_gets_specific_error(self):
        """Regression: album/playlist links fell through to the audio-URL path."""
        result = InputProcessor().process_input(
            "https://open.spotify.com/album/4uLU6hMCjMI75M1A2tKUQC"
        )

        assert result["success"] is False
        assert "album" in result["error"]
        assert "track" in result["error"]

    def test_unsupported_url_scheme(self):
        result = InputProcessor().process_input("ftp://example.com/song.mp3")

        assert result["success"] is False
        assert "ftp" in result["error"]
        assert "http" in result["error"]

    def test_empty_input(self):
        result = InputProcessor().process_input("   ")

        assert result["success"] is False
        assert "No input" in result["error"]


class TestInputRouting:
    """Routing of the supported input types."""

    def test_international_spotify_link_is_spotify(self):
        """Regression: /intl-xx/ share links were treated as audio URLs."""
        processor = InputProcessor()
        url = "https://open.spotify.com/intl-de/track/4uLU6hMCjMI75M1A2tKUQC"

        assert processor.determine_input_type(url) == "spotify_url"

    def test_non_http_url_is_not_an_audio_url(self):
        assert InputProcessor().determine_input_type("ftp://x/y.mp3") == "invalid"

    def test_validate_audio_url_makes_no_http_request(self, monkeypatch):
        """Validation must not probe the server (HEAD is often rejected); the
        download itself decides whether the response is audio."""
        processor = InputProcessor()

        def fail(*args, **kwargs):
            raise AssertionError("validate_audio_url made an HTTP request")

        monkeypatch.setattr("requests.Session.request", fail)

        result = processor.validate_audio_url("http://93.184.216.34/stream")

        assert result["valid"] is True

    def test_validate_audio_url_rejects_private_host(self):
        result = InputProcessor().validate_audio_url("http://127.0.0.1/song.mp3")

        assert result["valid"] is False
        assert "non-public" in result["error"]

    def test_local_file_result_records_source(self, tmp_path):
        audio = tmp_path / "song.mp3"
        audio.write_bytes(b"x")

        result = InputProcessor().process_input(str(audio))

        assert result["success"] is True
        assert result["source"] == str(audio.absolute())

    @patch("music_stem_separator.input_processor.SpotifyHandler")
    def test_spotify_result_records_source_and_match(self, mock_handler_class):
        url = "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"
        mock_handler_class.return_value.download_track.return_value = {
            "success": True,
            "file_path": "/tmp/x/Artist - Title.mp3",
            "matched_title": "Artist - Title",
            "matched_source": "https://yt.example/x",
        }

        result = InputProcessor().process_input(url, "/tmp/x")

        assert result["source"] == url
        assert result["track_id"] == "4uLU6hMCjMI75M1A2tKUQC"
        assert result["matched_title"] == "Artist - Title"
        assert result["matched_source"] == "https://yt.example/x"

    @patch("music_stem_separator.input_processor.URLDownloader")
    def test_audio_url_result_records_source(self, mock_downloader_class):
        url = "https://example.com/music/song.mp3"
        downloader = mock_downloader_class.return_value
        downloader.is_valid_url.return_value = True
        downloader.is_safe_url.return_value = True
        downloader.download_file.return_value = {
            "success": True,
            "file_path": "/tmp/x/song.mp3",
            "file_size_mb": 1.0,
        }

        result = InputProcessor().process_input(url, "/tmp/x")

        assert result["success"] is True
        assert result["input_type"] == "audio_url"
        assert result["source"] == url
