"""Spotify track download functionality using spotdl."""

import os
import re
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

try:
    from spotdl import Spotdl
except ImportError as e:
    raise ImportError(f"spotdl not installed: {e}")


logger = logging.getLogger(__name__)

# Spotify links come as web URLs (optionally with a locale prefix such as
# /intl-de/ on share links) or as spotify: URIs. These two patterns are the
# single source of truth for recognising them; group 1 is the link type
# (track, album, playlist, ...) and group 2 the ID.
_SPOTIFY_URL_RE = re.compile(
    r"https?://open\.spotify\.com/(?:intl-[A-Za-z-]+/)?([a-z]+)/([A-Za-z0-9]+)"
)
_SPOTIFY_URI_RE = re.compile(r"spotify:([a-z]+):([A-Za-z0-9]+)")


def _parse_spotify_link(url: str) -> Optional[Tuple[str, str]]:
    """Return (link type, ID) for a Spotify URL or URI, or None."""
    if not url or not isinstance(url, str):
        return None
    url = url.strip()
    match = _SPOTIFY_URL_RE.match(url) or _SPOTIFY_URI_RE.match(url)
    return (match.group(1), match.group(2)) if match else None


def spotify_link_type(url: str) -> Optional[str]:
    """
    Classify a Spotify link.

    Args:
        url: Candidate Spotify URL or URI

    Returns:
        'track', 'album', 'playlist', etc., or None if not a Spotify link
    """
    parsed = _parse_spotify_link(url)
    return parsed[0] if parsed else None


def is_spotify_url(url: str) -> bool:
    """Return True if ``url`` is a valid Spotify track URL or URI."""
    return spotify_link_type(url) == "track"


def extract_track_id(url: str) -> Optional[str]:
    """Extract the Spotify track ID from a URL or URI, or None if absent."""
    parsed = _parse_spotify_link(url)
    if not parsed or parsed[0] != "track":
        return None
    return parsed[1]


def canonical_track_url(url: str) -> Optional[str]:
    """
    Normalise any accepted track link to https://open.spotify.com/track/<id>.

    Args:
        url: Spotify track URL or URI

    Returns:
        Canonical track URL, or None if ``url`` is not a track link
    """
    track_id = extract_track_id(url)
    return f"https://open.spotify.com/track/{track_id}" if track_id else None


class SpotifyHandler:
    """Handler for downloading tracks from Spotify using spotdl."""

    # spotdl accepts "auto", "disable", or a constant bitrate like "320k".
    # "auto" keeps the source bitrate (highest fidelity available).
    _LEGACY_QUALITY_ALIASES = {"best": "auto"}

    # YouTube Music is spotdl's most reliable provider, with plain YouTube as a
    # fallback. SoundCloud is intentionally omitted: it requires scraping a
    # client_id from SoundCloud's JS assets, which breaks whenever they change
    # that page and would fail the whole download even when YouTube would work.
    # Override with the STEMBLER_AUDIO_PROVIDERS env var (comma-separated), e.g.
    # "youtube-music,youtube,soundcloud".
    DEFAULT_AUDIO_PROVIDERS = ["youtube-music", "youtube"]

    # spotdl's Spotify client is a process-wide singleton that raises if it is
    # initialised twice, so one Spotdl instance is created on first use and
    # shared by every handler. Its format, bitrate and providers are therefore
    # fixed by whichever handler downloads first; only the output location
    # changes per download.
    _shared_client: Optional["Spotdl"] = None

    def __init__(self, output_format: str = "mp3", quality: str = "auto"):
        """
        Initialize the Spotify handler.

        Args:
            output_format: Audio format for downloads (mp3, wav, flac, etc.)
            quality: spotdl bitrate: "auto", "disable", or "8k".."320k".
                The legacy value "best" is treated as "auto".
        """
        self.output_format = output_format
        self.quality = self._LEGACY_QUALITY_ALIASES.get(quality, quality)
        self.audio_providers = self._resolve_audio_providers()

        logger.info(
            f"Initialized SpotifyHandler with format: {output_format}, "
            f"quality: {self.quality}, providers: {self.audio_providers}"
        )

    @classmethod
    def _resolve_audio_providers(cls) -> List[str]:
        """Audio providers from STEMBLER_AUDIO_PROVIDERS, else the defaults."""
        override = os.getenv("STEMBLER_AUDIO_PROVIDERS")
        if override:
            providers = [p.strip() for p in override.split(",") if p.strip()]
            if providers:
                return providers
        return list(cls.DEFAULT_AUDIO_PROVIDERS)

    def _get_client(self, output_template: str) -> "Spotdl":
        """
        Get the shared spotdl client, pointed at ``output_template``.

        Args:
            output_template: spotdl output path template for this download

        Returns:
            The shared Spotdl instance
        """
        cls = type(self)
        if cls._shared_client is None:
            client_id, client_secret = self._get_credentials()
            # filter_results is disabled because YouTube API changes have made
            # spotdl's strict filtering too aggressive.
            # spotdl 4.6+ defaults to an unofficial Spotify client that ignores
            # these credentials; ask for the official Web API explicitly.
            cls._shared_client = Spotdl(
                client_id=client_id,
                client_secret=client_secret,
                use_official_api=True,
                downloader_settings={
                    "audio_providers": self.audio_providers,
                    "output": output_template,
                    "format": self.output_format,
                    "bitrate": self.quality,
                    "filter_results": False,
                },
            )

        # The downloader reads its output template at download time, so it can
        # be repointed for each call.
        cls._shared_client.downloader.settings["output"] = output_template
        return cls._shared_client

    def _get_credentials(self) -> Tuple[str, str]:
        """
        Read Spotify credentials from the environment.

        Credentials are read lazily (at download time) rather than in __init__ so
        the handler can be constructed and its URL helpers used without them.

        Returns:
            Tuple of (client_id, client_secret)

        Raises:
            ValueError: if either credential is missing
        """
        client_id = os.getenv("SPOTIFY_CLIENT_ID")
        client_secret = os.getenv("SPOTIFY_CLIENT_SECRET")

        if not client_id or not client_secret:
            raise ValueError(
                "Spotify credentials not found. Please set SPOTIFY_CLIENT_ID and "
                "SPOTIFY_CLIENT_SECRET environment variables. "
                "Get them from https://developer.spotify.com/dashboard"
            )

        return client_id, client_secret

    def is_spotify_url(self, url: str) -> bool:
        """
        Check if the provided URL is a valid Spotify track URL.

        Args:
            url: URL to validate

        Returns:
            True if valid Spotify track URL, False otherwise
        """
        return is_spotify_url(url)

    def extract_track_id(self, url: str) -> Optional[str]:
        """
        Extract the Spotify track ID from a URL.

        Args:
            url: Spotify URL or URI

        Returns:
            Track ID if found, None otherwise
        """
        return extract_track_id(url)

    def download_track(self, spotify_url: str, output_dir: Union[str, Path]) -> Dict:
        """
        Download a track from Spotify.

        Args:
            spotify_url: Spotify track URL or URI
            output_dir: Directory to save the downloaded file

        Returns:
            Dictionary with download results and metadata
        """
        track_id = None
        try:
            track_id = self.extract_track_id(spotify_url)
            if not track_id:
                raise ValueError(f"Invalid Spotify URL: {spotify_url}")

            output_dir = Path(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)

            spotdl = self._get_client(
                str(output_dir / "{artists} - {title}.{output-ext}")
            )

            logger.info(f"Downloading Spotify track: {track_id}")

            # Hand spotdl the canonical URL (no locale prefix or query string).
            songs = spotdl.search([canonical_track_url(spotify_url)])
            if not songs:
                raise Exception("No songs found for the given URL")

            song, downloaded_file = spotdl.download(songs[0])

            if not downloaded_file or not os.path.exists(downloaded_file):
                raise Exception(f"Download failed or file not found: {downloaded_file}")

            # The audio comes from whatever the provider search matched, which
            # is not guaranteed to be the same recording. Report the match so a
            # wrong one (live version, cover, remaster) is visible.
            matched_title = getattr(song, "display_name", None)
            matched_source = getattr(song, "download_url", None)
            logger.info(f"Matched '{matched_title}' from {matched_source}")

            return {
                "success": True,
                "spotify_url": spotify_url,
                "track_id": track_id,
                "file_path": str(downloaded_file),
                "output_dir": str(output_dir),
                "format": self.output_format,
                "quality": self.quality,
                "matched_title": matched_title,
                "matched_source": matched_source,
            }

        except Exception as e:
            error_msg = str(e)
            if (
                "No results found" in error_msg
                or "Requested format is not available" in error_msg
            ) and track_id:
                error_msg = (
                    f"No downloadable match was found for track '{track_id}' on "
                    f"{', '.join(self.audio_providers)} ({error_msg}). "
                    "Try a different song or use a local audio file instead."
                )
            logger.error(f"Spotify download failed: {error_msg}")
            return {"success": False, "spotify_url": spotify_url, "error": error_msg}

    def get_download_path(self, output_dir: Union[str, Path], track_id: str) -> Path:
        """
        Generate expected download path for a track.

        Args:
            output_dir: Output directory
            track_id: Spotify track ID

        Returns:
            Expected file path
        """
        output_dir = Path(output_dir)
        filename = f"spotify_{track_id}.{self.output_format}"
        return output_dir / filename

    def batch_download(
        self, spotify_urls: List[str], output_dir: Union[str, Path]
    ) -> Dict:
        """
        Download multiple tracks from Spotify.

        Args:
            spotify_urls: List of Spotify URLs
            output_dir: Directory to save downloaded files

        Returns:
            Dictionary with batch download results
        """
        results = {
            "success": True,
            "downloaded": [],
            "failed": [],
            "total": len(spotify_urls),
        }

        for url in spotify_urls:
            result = self.download_track(url, output_dir)
            if result["success"]:
                results["downloaded"].append(result)
            else:
                results["failed"].append(result)
                results["success"] = False

        logger.info(
            f"Batch download completed: {len(results['downloaded'])}/{results['total']} successful"
        )
        return results

    def cleanup_temp_files(self, file_paths: List[str]) -> None:
        """
        Clean up temporary downloaded files.

        Args:
            file_paths: List of file paths to remove
        """
        for file_path in file_paths:
            try:
                if os.path.exists(file_path):
                    os.remove(file_path)
                    logger.debug(f"Cleaned up temporary file: {file_path}")
            except Exception as e:
                logger.warning(f"Failed to clean up {file_path}: {e}")

    def get_track_metadata(self, spotify_url: str) -> Dict:
        """
        Get metadata for a Spotify track without downloading.

        Args:
            spotify_url: Spotify track URL

        Returns:
            Track metadata dictionary
        """
        try:
            if not self.is_spotify_url(spotify_url):
                raise ValueError(f"Invalid Spotify URL: {spotify_url}")

            track_id = self.extract_track_id(spotify_url)

            # This would typically use the Spotify Web API
            # For now, return basic info
            return {"track_id": track_id, "spotify_url": spotify_url, "type": "track"}

        except Exception as e:
            logger.error(f"Failed to get track metadata: {e}")
            return {"error": str(e)}
