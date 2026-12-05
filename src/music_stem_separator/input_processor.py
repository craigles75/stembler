"""Input validation and routing for local files and Spotify URLs."""

import os
import logging
import tempfile
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

from .constants import SUPPORTED_AUDIO_FORMATS
from .spotify_handler import (
    SpotifyHandler,
    extract_track_id as extract_spotify_track_id,
    is_spotify_url,
    spotify_link_type,
)
from .url_downloader import ALLOWED_SCHEMES, URLDownloader


logger = logging.getLogger(__name__)


class InputProcessor:
    """Processor for validating and routing different input types."""

    SUPPORTED_FORMATS = list(SUPPORTED_AUDIO_FORMATS)

    def __init__(self):
        """Initialize the input processor."""
        self.spotify_handler = None  # Lazy initialization
        self.url_downloader = None  # Lazy initialization
        logger.info("Initialized InputProcessor")

    def determine_input_type(self, input_path: str) -> str:
        """
        Determine the type of input (local file, Spotify URL, etc.).

        Args:
            input_path: Input string to analyze

        Returns:
            Input type: 'local_file', 'spotify_url', 'audio_url', or 'invalid'
        """
        if not input_path or not isinstance(input_path, str):
            return "invalid"

        cleaned_input = self.clean_input_path(input_path)

        # Check if it's a Spotify URL
        if self._is_spotify_url(cleaned_input):
            return "spotify_url"

        # Other Spotify links (albums, playlists, ...) are web URLs but not
        # audio; don't let them fall through to the audio-URL path.
        if spotify_link_type(cleaned_input):
            return "invalid"

        # Check if it's a local file
        if self._is_local_file(cleaned_input):
            return "local_file"

        # Check if it's a URL
        if self._is_url(cleaned_input):
            return "audio_url"

        return "invalid"

    def _is_spotify_url(self, input_str: str) -> bool:
        """Check if input is a Spotify URL."""
        return is_spotify_url(input_str)

    def _is_local_file(self, input_str: str) -> bool:
        """Check if input is a local file path."""
        try:
            path = Path(input_str)
            return path.exists() and path.is_file()
        except (OSError, ValueError):
            return False

    def _is_url(self, input_str: str) -> bool:
        """Check if input is an http(s) URL."""
        try:
            result = urlparse(input_str)
            return result.scheme in ALLOWED_SCHEMES and bool(result.netloc)
        except Exception:
            return False

    def _describe_invalid_input(self, input_path: str) -> str:
        """
        Explain why an input was not recognised.

        Args:
            input_path: The raw input string

        Returns:
            A specific, user-facing error message
        """
        cleaned = self.clean_input_path(input_path)
        if not cleaned:
            return "No input provided"

        link_type = spotify_link_type(cleaned)
        if link_type:
            return (
                f"Spotify {link_type} links are not supported; "
                "only single track links can be processed"
            )

        if "://" in cleaned:
            scheme = urlparse(cleaned).scheme or "unknown"
            return (
                f"Unsupported URL scheme '{scheme}': only http and https "
                "URLs can be downloaded"
            )

        # Anything else was meant as a local path; say exactly what is wrong
        # with it (not found, a directory, unsupported format, unreadable).
        validation = self.validate_local_file(cleaned)
        return validation.get("error", f"Invalid or unsupported input: {cleaned}")

    def validate_local_file(self, file_path: str) -> Dict:
        """
        Validate a local audio file.

        Args:
            file_path: Path to the local file

        Returns:
            Validation result dictionary
        """
        try:
            file_path = self.clean_input_path(file_path)
            path = Path(file_path)

            if not path.exists():
                return {"valid": False, "error": f"File not found: {file_path}"}

            if not path.is_file():
                return {"valid": False, "error": f"Path is not a file: {file_path}"}

            file_format = path.suffix.lower()
            if file_format not in self.SUPPORTED_FORMATS:
                return {
                    "valid": False,
                    "error": f"Unsupported format: {file_format}. Supported: {', '.join(self.SUPPORTED_FORMATS)}",
                }

            # Check if file is readable
            if not os.access(file_path, os.R_OK):
                return {"valid": False, "error": f"File is not readable: {file_path}"}

            return {
                "valid": True,
                "file_path": str(path.absolute()),
                "format": file_format,
                "size_bytes": path.stat().st_size,
            }

        except Exception as e:
            return {"valid": False, "error": f"Validation error: {str(e)}"}

    def validate_spotify_url(self, url: str) -> Dict:
        """
        Validate a Spotify URL.

        Args:
            url: Spotify URL to validate

        Returns:
            Validation result dictionary
        """
        try:
            if not self._is_spotify_url(url):
                return {"valid": False, "error": "Invalid Spotify URL format"}

            # Extract track ID
            track_id = self._extract_spotify_track_id(url)
            if not track_id:
                return {
                    "valid": False,
                    "error": "Could not extract track ID from Spotify URL",
                }

            return {
                "valid": True,
                "url": url,
                "track_id": track_id,
                "type": "spotify_track",
            }

        except Exception as e:
            return {"valid": False, "error": f"Spotify URL validation error: {str(e)}"}

    def validate_audio_url(self, url: str) -> Dict:
        """
        Validate an audio URL.

        Args:
            url: URL to validate

        Returns:
            Validation result dictionary
        """
        try:
            if not self._is_url(url):
                return {"valid": False, "error": "Invalid URL format"}

            # Initialize URL downloader if needed
            if not self.url_downloader:
                self.url_downloader = URLDownloader()

            # Only the URL itself is checked here. Whether the response is
            # audio is decided by the download, from the response it actually
            # gets: probing first with HEAD fails on servers that reject HEAD.
            if not self.url_downloader.is_safe_url(url):
                return {
                    "valid": False,
                    "error": f"Refusing to access non-public host: {url}",
                }

            return {"valid": True, "url": url, "type": "audio_url"}

        except Exception as e:
            return {"valid": False, "error": f"URL validation error: {str(e)}"}

    def _extract_spotify_track_id(self, url: str) -> Optional[str]:
        """Extract track ID from Spotify URL."""
        return extract_spotify_track_id(url)

    def process_input(self, input_path: str, temp_dir: Optional[str] = None) -> Dict:
        """
        Process input and return audio file path ready for stem separation.

        Args:
            input_path: Input file path, Spotify track link or audio URL
            temp_dir: Directory for downloads (defaults to a folder in the
                system temp directory)

        Returns:
            Processing result dictionary with audio file path. Successful
            results include "source": the original path or URL.
        """
        try:
            input_type = self.determine_input_type(input_path)
            cleaned_input = self.clean_input_path(input_path)

            if not temp_dir:
                temp_dir = str(Path(tempfile.gettempdir()) / "music_stem_separator")

            if input_type == "local_file":
                return self._process_local_file(cleaned_input)
            elif input_type == "spotify_url":
                return self._process_spotify_url(cleaned_input, temp_dir)
            elif input_type == "audio_url":
                return self._process_audio_url(cleaned_input, temp_dir)
            else:
                return {
                    "success": False,
                    "error": self._describe_invalid_input(input_path),
                }

        except Exception as e:
            logger.error(f"Input processing failed: {str(e)}")
            return {"success": False, "error": f"Processing error: {str(e)}"}

    def _process_local_file(self, file_path: str) -> Dict:
        """Process local audio file."""
        validation = self.validate_local_file(file_path)

        if not validation["valid"]:
            return {"success": False, "error": validation["error"]}

        return {
            "success": True,
            "input_type": "local_file",
            "audio_file": validation["file_path"],
            "source": validation["file_path"],
            "format": validation["format"],
            "size_bytes": validation["size_bytes"],
        }

    def _process_spotify_url(self, url: str, temp_dir: str) -> Dict:
        """Process Spotify URL by downloading the track."""
        validation = self.validate_spotify_url(url)

        if not validation["valid"]:
            return {"success": False, "error": validation["error"]}

        # Initialize Spotify handler if needed
        if not self.spotify_handler:
            self.spotify_handler = SpotifyHandler()

        # Download the track
        download_result = self.spotify_handler.download_track(url, temp_dir)

        if not download_result["success"]:
            return {
                "success": False,
                "error": f"Spotify download failed: {download_result.get('error', 'Unknown error')}",
            }

        return {
            "success": True,
            "input_type": "spotify_url",
            "audio_file": download_result["file_path"],
            "source": url,
            "track_id": validation["track_id"],
            "original_url": url,
            "matched_title": download_result.get("matched_title"),
            "matched_source": download_result.get("matched_source"),
            "temp_file": True,  # Mark as temporary for cleanup
        }

    def _process_audio_url(self, url: str, temp_dir: str) -> Dict:
        """Process audio URL by downloading the file."""
        validation = self.validate_audio_url(url)

        if not validation["valid"]:
            return {"success": False, "error": validation["error"]}

        # Initialize URL downloader if needed
        if not self.url_downloader:
            self.url_downloader = URLDownloader()

        # Download the file
        download_result = self.url_downloader.download_file(url, temp_dir)

        if not download_result["success"]:
            return {
                "success": False,
                "error": f"URL download failed: {download_result.get('error', 'Unknown error')}",
            }

        return {
            "success": True,
            "input_type": "audio_url",
            "audio_file": download_result["file_path"],
            "source": url,
            "url": url,
            "file_size_mb": download_result.get("file_size_mb", 0),
            "temp_file": True,
        }

    def clean_input_path(self, input_path: str) -> str:
        """
        Clean and normalize input path string.

        Args:
            input_path: Raw input path

        Returns:
            Cleaned path string
        """
        if not input_path:
            return ""

        # Strip whitespace
        cleaned = input_path.strip()

        # Remove surrounding quotes
        if (cleaned.startswith('"') and cleaned.endswith('"')) or (
            cleaned.startswith("'") and cleaned.endswith("'")
        ):
            cleaned = cleaned[1:-1]

        return cleaned

    def get_supported_formats(self) -> List[str]:
        """
        Get list of supported audio formats.

        Returns:
            List of supported file extensions
        """
        return self.SUPPORTED_FORMATS.copy()

    def cleanup_temp_files(self, file_paths: List[str]) -> None:
        """
        Clean up temporary files.

        Args:
            file_paths: List of file paths to remove
        """
        if self.spotify_handler:
            self.spotify_handler.cleanup_temp_files(file_paths)

        if self.url_downloader:
            self.url_downloader.cleanup_temp_files(file_paths)
