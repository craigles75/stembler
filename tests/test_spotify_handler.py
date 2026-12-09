"""Tests for the Spotify handler module."""

import tempfile
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pytest

from music_stem_separator.spotify_handler import (
    SpotifyHandler,
    canonical_track_url,
    spotify_link_type,
)

TRACK_ID = "4uLU6hMCjMI75M1A2tKUQC"
TRACK_URL = f"https://open.spotify.com/track/{TRACK_ID}"


@pytest.fixture(autouse=True)
def _reset_shared_client(monkeypatch):
    """Each test starts without a cached spotdl client."""
    monkeypatch.setattr(SpotifyHandler, "_shared_client", None)


@pytest.fixture
def credentials(monkeypatch):
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", "test_id")
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "test_secret")


def _fake_spotdl(mock_spotdl_class, downloaded_file):
    """Configure the patched Spotdl class to 'download' ``downloaded_file``."""
    client = MagicMock()
    client.downloader.settings = {}
    mock_spotdl_class.return_value = client
    song = Mock(display_name="Artist - Title", download_url="https://yt.example/x")
    client.search.return_value = [song]
    client.download.return_value = (song, downloaded_file)
    return client


class TestSpotifyHandler:
    """Test cases for the SpotifyHandler class."""

    def test_spotify_handler_initialization(self):
        """Test that SpotifyHandler initializes correctly."""
        handler = SpotifyHandler()
        assert handler.output_format == "mp3"
        assert handler.quality == "auto"

    def test_spotify_handler_custom_initialization(self):
        """Test SpotifyHandler with custom settings."""
        handler = SpotifyHandler(output_format="wav", quality="320k")
        assert handler.output_format == "wav"
        assert handler.quality == "320k"

    def test_is_spotify_url_valid(self):
        """Test Spotify URL validation."""
        handler = SpotifyHandler()

        valid_urls = [
            "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
            "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC?si=abc123",
            "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
            # Share links from non-US locales carry an /intl-xx/ prefix.
            "https://open.spotify.com/intl-de/track/4uLU6hMCjMI75M1A2tKUQC",
            "https://open.spotify.com/intl-pt-BR/track/4uLU6hMCjMI75M1A2tKUQC?si=x",
        ]

        for url in valid_urls:
            assert handler.is_spotify_url(url), url

    def test_is_spotify_url_invalid(self):
        """Test invalid URL rejection."""
        handler = SpotifyHandler()

        invalid_urls = [
            "https://youtube.com/watch?v=abc123",
            "https://soundcloud.com/artist/track",
            "not_a_url",
            "",
            "https://open.spotify.com/playlist/abc123",  # Playlist, not track
        ]

        for url in invalid_urls:
            assert not handler.is_spotify_url(url)

    def test_extract_track_id(self):
        """Test track ID extraction from Spotify URLs."""
        handler = SpotifyHandler()

        test_cases = [
            (
                "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
                "4uLU6hMCjMI75M1A2tKUQC",
            ),
            (
                "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC?si=abc123",
                "4uLU6hMCjMI75M1A2tKUQC",
            ),
            ("spotify:track:4uLU6hMCjMI75M1A2tKUQC", "4uLU6hMCjMI75M1A2tKUQC"),
            (
                "https://open.spotify.com/intl-de/track/4uLU6hMCjMI75M1A2tKUQC?si=x",
                "4uLU6hMCjMI75M1A2tKUQC",
            ),
        ]

        for url, expected_id in test_cases:
            assert handler.extract_track_id(url) == expected_id

    def test_canonical_track_url(self):
        """Every accepted form normalises to the plain track URL."""
        for url in (
            TRACK_URL,
            f"{TRACK_URL}?si=abc",
            f"spotify:track:{TRACK_ID}",
            f"https://open.spotify.com/intl-de/track/{TRACK_ID}",
        ):
            assert canonical_track_url(url) == TRACK_URL

        assert canonical_track_url("https://example.com/a.mp3") is None

    def test_spotify_link_type(self):
        """Spotify links are classified so non-track links get a clear error."""
        assert spotify_link_type(TRACK_URL) == "track"
        assert spotify_link_type(f"spotify:track:{TRACK_ID}") == "track"
        assert spotify_link_type("https://open.spotify.com/album/abc123") == "album"
        assert (
            spotify_link_type("https://open.spotify.com/intl-de/playlist/abc123")
            == "playlist"
        )
        assert spotify_link_type("spotify:album:abc123") == "album"
        assert spotify_link_type("https://example.com/track/abc") is None
        assert spotify_link_type("song.mp3") is None

    @patch("music_stem_separator.spotify_handler.Spotdl")
    def test_download_track_success(self, mock_spotdl_class, tmp_path, credentials):
        """Test successful track download (spotdl search + download)."""
        downloaded = tmp_path / "Artist - Title.mp3"
        downloaded.write_bytes(b"audio")
        _fake_spotdl(mock_spotdl_class, downloaded)

        result = SpotifyHandler().download_track(TRACK_URL, str(tmp_path))

        assert result["success"] is True
        assert result["file_path"] == str(downloaded)
        assert result["track_id"] == TRACK_ID
        # What was matched is reported so a wrong match is visible.
        assert result["matched_title"] == "Artist - Title"
        assert result["matched_source"] == "https://yt.example/x"

    @patch("music_stem_separator.spotify_handler.Spotdl")
    def test_download_track_uses_official_spotify_api(
        self, mock_spotdl_class, tmp_path, credentials
    ):
        """spotdl 4.6 defaults to an unofficial Spotify client that ignores
        the configured credentials; the handler must ask for the official
        Web API so the user's own credentials are what is used."""
        downloaded = tmp_path / "song.mp3"
        downloaded.write_bytes(b"audio")
        _fake_spotdl(mock_spotdl_class, downloaded)

        SpotifyHandler().download_track(TRACK_URL, str(tmp_path))

        kwargs = mock_spotdl_class.call_args.kwargs
        assert kwargs["use_official_api"] is True
        assert kwargs["client_id"] == "test_id"
        assert kwargs["client_secret"] == "test_secret"

    @patch("music_stem_separator.spotify_handler.Spotdl")
    def test_download_track_sends_canonical_url(
        self, mock_spotdl_class, tmp_path, credentials
    ):
        """An /intl-xx/ link is normalised before it is handed to spotdl."""
        downloaded = tmp_path / "song.mp3"
        downloaded.write_bytes(b"audio")
        client = _fake_spotdl(mock_spotdl_class, downloaded)

        result = SpotifyHandler().download_track(
            f"https://open.spotify.com/intl-de/track/{TRACK_ID}?si=x", str(tmp_path)
        )

        assert result["success"] is True
        client.search.assert_called_once_with([TRACK_URL])

    @patch("music_stem_separator.spotify_handler.Spotdl")
    def test_download_track_reuses_spotdl_client(
        self, mock_spotdl_class, tmp_path, credentials
    ):
        """spotdl's Spotify client is a process-wide singleton that raises if
        initialised twice, so a second download must reuse the first client."""
        downloaded = tmp_path / "song.mp3"
        downloaded.write_bytes(b"audio")
        client = _fake_spotdl(mock_spotdl_class, downloaded)
        first_dir, second_dir = tmp_path / "one", tmp_path / "two"

        first = SpotifyHandler().download_track(TRACK_URL, first_dir)
        second = SpotifyHandler().download_track(TRACK_URL, second_dir)

        assert first["success"] is True and second["success"] is True
        mock_spotdl_class.assert_called_once()
        # The output location still follows each call.
        assert client.downloader.settings["output"].startswith(str(second_dir))

    @patch("music_stem_separator.spotify_handler.Spotdl")
    def test_batch_download(self, mock_spotdl_class, tmp_path, credentials):
        """Several tracks can be downloaded in one process."""
        downloaded = tmp_path / "song.mp3"
        downloaded.write_bytes(b"audio")
        _fake_spotdl(mock_spotdl_class, downloaded)

        results = SpotifyHandler().batch_download(
            [TRACK_URL, f"spotify:track:{TRACK_ID}", "not a spotify url"], tmp_path
        )

        assert results["total"] == 3
        assert len(results["downloaded"]) == 2
        assert len(results["failed"]) == 1
        assert results["success"] is False

    @patch("music_stem_separator.spotify_handler.Spotdl")
    def test_download_track_failure(self, mock_spotdl_class, tmp_path, credentials):
        """Test download failure handling."""
        client = _fake_spotdl(mock_spotdl_class, None)
        client.download.side_effect = Exception("Download failed")

        result = SpotifyHandler().download_track(TRACK_URL, str(tmp_path))

        assert result["success"] is False
        assert "Download failed" in result["error"]

    @patch("music_stem_separator.spotify_handler.Spotdl")
    def test_download_track_no_match_message(
        self, mock_spotdl_class, tmp_path, credentials
    ):
        """A failed lookup says what happened without guessing at the cause."""
        client = _fake_spotdl(mock_spotdl_class, None)
        client.download.side_effect = Exception("No results found for song: X")

        result = SpotifyHandler().download_track(TRACK_URL, str(tmp_path))

        assert result["success"] is False
        assert "No downloadable match" in result["error"]
        assert "youtube-music" in result["error"]
        assert "copyright" not in result["error"].lower()

    @patch("music_stem_separator.spotify_handler.Spotdl")
    def test_download_track_missing_file(
        self, mock_spotdl_class, tmp_path, credentials
    ):
        """spotdl returning no file is reported as a failure."""
        _fake_spotdl(mock_spotdl_class, None)

        result = SpotifyHandler().download_track(TRACK_URL, str(tmp_path))

        assert result["success"] is False

    def test_download_track_invalid_url(self, tmp_path):
        """An invalid URL is reported cleanly (regression: the error handler
        referenced the track ID before it was assigned)."""
        result = SpotifyHandler().download_track(
            "No results found / not a url", str(tmp_path)
        )

        assert result["success"] is False
        assert "Invalid Spotify URL" in result["error"]

    def test_download_track_missing_credentials(self, tmp_path, monkeypatch):
        """Missing credentials produce an actionable error."""
        monkeypatch.delenv("SPOTIFY_CLIENT_ID", raising=False)
        monkeypatch.delenv("SPOTIFY_CLIENT_SECRET", raising=False)

        result = SpotifyHandler().download_track(TRACK_URL, str(tmp_path))

        assert result["success"] is False
        assert "SPOTIFY_CLIENT_ID" in result["error"]

    def test_get_download_path(self):
        """Test download path generation."""
        handler = SpotifyHandler()

        output_dir = "/tmp/downloads"
        track_id = "4uLU6hMCjMI75M1A2tKUQC"

        path = handler.get_download_path(output_dir, track_id)

        assert str(path).startswith(output_dir)
        assert track_id in str(path)
        assert str(path).endswith(".mp3")

    def test_cleanup_temp_files(self):
        """Test temporary file cleanup."""
        handler = SpotifyHandler()

        with tempfile.TemporaryDirectory() as temp_dir:
            test_file = Path(temp_dir) / "test.mp3"
            test_file.touch()

            assert test_file.exists()
            handler.cleanup_temp_files([str(test_file)])
            assert not test_file.exists()
