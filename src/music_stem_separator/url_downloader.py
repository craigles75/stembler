"""URL download functionality for audio files."""

import ipaddress
import os
import logging
import re
import socket
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional
from urllib.parse import unquote, urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .constants import SUPPORTED_AUDIO_FORMATS

logger = logging.getLogger(__name__)

ALLOWED_SCHEMES = {"http", "https"}


class URLDownloader:
    """Handler for downloading audio files from URLs."""

    # Redirects are followed by hand (see _open) so each hop can be checked.
    MAX_REDIRECTS = 5

    # Content types accepted as audio, mapped to the extension used when the
    # URL itself has no recognisable audio extension.
    AUDIO_CONTENT_TYPES = {
        "audio/mpeg": ".mp3",
        "audio/mp3": ".mp3",
        "audio/wav": ".wav",
        "audio/x-wav": ".wav",
        "audio/wave": ".wav",
        "audio/flac": ".flac",
        "audio/x-flac": ".flac",
        "audio/mp4": ".m4a",
        "audio/x-m4a": ".m4a",
        "audio/aac": ".aac",
        "audio/ogg": ".ogg",
    }

    # Content types that are never audio, even when the URL ends in ".mp3"
    # (typically an error or login page served in place of the file).
    NON_AUDIO_CONTENT_PREFIXES = ("text/", "application/json", "application/xml")

    DEFAULT_FILENAME_STEM = "downloaded_audio"

    def __init__(
        self,
        timeout: int = 30,
        max_retries: int = 3,
        max_file_size_mb: float = 500,
        allow_private_hosts: bool = False,
    ):
        """
        Initialize the URL downloader.

        Args:
            timeout: Request timeout in seconds
            max_retries: Maximum number of retry attempts
            max_file_size_mb: Reject/abort downloads larger than this many MB
            allow_private_hosts: If True, skip the SSRF guard that blocks
                private/loopback/link-local addresses (default False)
        """
        self.timeout = timeout
        self.max_retries = max_retries
        self.max_file_size_mb = max_file_size_mb
        self.allow_private_hosts = allow_private_hosts

        # Set up session with retry strategy
        self.session = requests.Session()
        retry_strategy = Retry(
            total=max_retries,
            backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

        # Set user agent to avoid blocking
        self.session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
            }
        )

        logger.info(
            f"Initialized URLDownloader with timeout: {timeout}s, max_retries: {max_retries}"
        )

    def is_valid_url(self, url: str) -> bool:
        """
        Check if the provided string is a valid http(s) URL.

        Args:
            url: URL to validate

        Returns:
            True if valid URL, False otherwise
        """
        try:
            result = urlparse(url)
            return result.scheme in ALLOWED_SCHEMES and bool(result.netloc)
        except Exception:
            return False

    def is_safe_url(self, url: str) -> bool:
        """
        Guard against SSRF by rejecting URLs whose host resolves to a
        non-public address (loopback, private, link-local, reserved).

        This checks the address the host resolves to now. The request itself
        resolves the host again, so a hostile DNS server that changes its
        answer between the two lookups (DNS rebinding) is not covered.

        Args:
            url: URL to check

        Returns:
            True if the host resolves only to public addresses, False otherwise
        """
        if self.allow_private_hosts:
            return True

        host = urlparse(url).hostname
        if not host:
            return False

        try:
            addr_infos = socket.getaddrinfo(host, None)
        except socket.gaierror as e:
            logger.debug(f"Could not resolve host {host}: {e}")
            return False

        for info in addr_infos:
            ip = ipaddress.ip_address(info[4][0])
            # An IPv4-mapped IPv6 address (::ffff:10.0.0.1) reaches the IPv4
            # host, so judge it by the address it maps to.
            if ip.version == 6 and ip.ipv4_mapped is not None:
                ip = ip.ipv4_mapped
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_reserved
                or ip.is_multicast
                or ip.is_unspecified
            ):
                logger.warning(f"Refusing to fetch non-public address for {host}: {ip}")
                return False

        return True

    def _open(self, url: str, method: str = "GET") -> requests.Response:
        """
        Open a streamed request, following redirects one hop at a time.

        Every hop (the original URL and each redirect target) must be a valid
        http(s) URL that passes the SSRF guard, so a public URL cannot bounce
        the request to an internal address.

        Args:
            url: URL to request
            method: HTTP method ("GET" or "HEAD")

        Returns:
            The final (non-redirect) response; the caller must close it

        Raises:
            ValueError: if a hop is invalid or unsafe, or there are too many
                redirects
        """
        for _ in range(self.MAX_REDIRECTS + 1):
            if not self.is_valid_url(url):
                raise ValueError(f"Invalid URL: {url}")

            if not self.is_safe_url(url):
                raise ValueError(f"Refusing to access non-public host: {url}")

            response = self.session.request(
                method, url, timeout=self.timeout, stream=True, allow_redirects=False
            )

            location = response.headers.get("location")
            if response.is_redirect and location:
                response.close()
                url = urljoin(url, location)
                continue

            return response

        raise ValueError(f"Too many redirects (more than {self.MAX_REDIRECTS})")

    @staticmethod
    def _url_extension(url: str) -> str:
        """Lower-cased file extension of a URL's path ('' if none)."""
        return PurePosixPath(unquote(urlparse(url).path)).suffix.lower()

    @staticmethod
    def _content_type(response: requests.Response) -> str:
        """Media type of a response without parameters, lower-cased."""
        return response.headers.get("content-type", "").split(";")[0].strip().lower()

    def has_audio_extension(self, url: str) -> bool:
        """
        Check if a URL's path ends in a supported audio extension.

        Args:
            url: URL to check

        Returns:
            True if the extension is a supported audio format
        """
        return self._url_extension(url) in SUPPORTED_AUDIO_FORMATS

    def _audio_extension_for(
        self, url: str, response: requests.Response
    ) -> Optional[str]:
        """
        Decide whether a response is audio and which extension to save it with.

        Args:
            url: The URL originally requested
            response: The final response for that URL

        Returns:
            File extension (e.g. ".mp3"), or None if this is not audio
        """
        content_type = self._content_type(response)

        if content_type.startswith(self.NON_AUDIO_CONTENT_PREFIXES):
            return None

        for candidate in (url, response.url):
            extension = self._url_extension(candidate)
            if extension in SUPPORTED_AUDIO_FORMATS:
                return extension

        return self.AUDIO_CONTENT_TYPES.get(content_type)

    def _filename_for(self, url: str, final_url: str, extension: str) -> str:
        """
        Build a safe local filename for a download from its URL.

        Args:
            url: The URL originally requested
            final_url: The URL after redirects
            extension: Extension to save with (including the dot)

        Returns:
            Filename with no directory components
        """
        stem = ""
        for candidate in (url, final_url):
            path = PurePosixPath(unquote(urlparse(candidate).path))
            if path.suffix.lower() in SUPPORTED_AUDIO_FORMATS:
                stem = path.stem
                break

        # Keep word characters and a few harmless punctuation marks; anything
        # else (path separators, control characters, shell metacharacters)
        # becomes an underscore.
        stem = re.sub(r"[^\w\-.,()&' ]", "_", stem).strip(". ")[:100]

        return f"{stem or self.DEFAULT_FILENAME_STEM}{extension}"

    def is_audio_url(self, url: str) -> bool:
        """
        Check if the URL points to an audio file.

        URLs with a supported audio extension are accepted without a network
        request; otherwise the content type is probed with a HEAD request.

        Args:
            url: URL to check

        Returns:
            True if URL appears to be an audio file, False otherwise
        """
        if not self.is_valid_url(url):
            return False

        if self.has_audio_extension(url):
            return True

        try:
            response = self._open(url, method="HEAD")
            try:
                return self._content_type(response) in self.AUDIO_CONTENT_TYPES
            finally:
                response.close()
        except Exception as e:
            logger.debug(f"Could not check content type for {url}: {e}")
            return False

    def download_file(
        self, url: str, output_dir: str, filename: Optional[str] = None
    ) -> Dict:
        """
        Download an audio file from a URL.

        A single GET is made; whether the response is audio is decided from
        that response (its URL and content type), so servers that reject HEAD
        requests still work.

        Args:
            url: URL to download from
            output_dir: Directory to save the file
            filename: Optional custom filename (if None, derived from the URL)

        Returns:
            Dictionary with download results and metadata
        """
        output_path = None
        try:
            output_dir = Path(output_dir)
            max_bytes = int(self.max_file_size_mb * 1024 * 1024)

            response = self._open(url)
            try:
                response.raise_for_status()

                extension = self._audio_extension_for(url, response)
                if extension is None:
                    raise ValueError(
                        "URL does not appear to be an audio file "
                        f"(content type: {self._content_type(response) or 'unknown'})"
                    )

                if not filename:
                    filename = self._filename_for(url, response.url, extension)

                # Get file size if available, and reject oversized downloads
                # up front.
                file_size = int(response.headers.get("content-length", 0))
                if file_size > max_bytes:
                    raise ValueError(
                        f"File too large: {file_size / (1024*1024):.1f} MB exceeds "
                        f"limit of {self.max_file_size_mb} MB"
                    )

                output_dir.mkdir(parents=True, exist_ok=True)
                output_path = output_dir / filename

                logger.info(f"Downloading audio file from: {url}")
                logger.info(f"Saving to: {output_path}")

                # Abort if the stream exceeds the cap (covers servers that
                # omit or misreport content-length).
                downloaded = 0
                with open(output_path, "wb") as f:
                    for chunk in response.iter_content(chunk_size=65536):
                        downloaded += len(chunk)
                        if downloaded > max_bytes:
                            raise ValueError(
                                f"Download aborted: exceeded size limit of "
                                f"{self.max_file_size_mb} MB"
                            )
                        f.write(chunk)
            finally:
                response.close()

            if downloaded == 0:
                raise ValueError("Download failed: file is empty")

            file_size_mb = downloaded / (1024 * 1024)
            logger.info(f"Download completed: {file_size_mb:.1f} MB")

            return {
                "success": True,
                "url": url,
                "file_path": str(output_path),
                "filename": filename,
                "file_size_mb": file_size_mb,
                "output_dir": str(output_dir),
            }

        except Exception as e:
            # Never leave a partial or rejected file behind.
            if output_path is not None:
                output_path.unlink(missing_ok=True)
            logger.error(f"URL download failed: {str(e)}")
            return {"success": False, "url": url, "error": str(e)}

    def get_file_info(self, url: str) -> Dict:
        """
        Get information about a file at a URL without downloading it.

        Uses a HEAD request, falling back to the headers of a GET for servers
        that do not allow HEAD.

        Args:
            url: URL to check

        Returns:
            Dictionary with file information
        """
        try:
            response = self._open(url, method="HEAD")
            response.close()
            if response.status_code >= 400:
                response = self._open(url, method="GET")
                response.close()
            response.raise_for_status()

            content_length = response.headers.get("content-length")
            file_size = int(content_length) if content_length else 0

            return {
                "valid": True,
                "url": url,
                "content_type": response.headers.get("content-type", ""),
                "file_size": file_size,
                "file_size_mb": file_size / (1024 * 1024) if file_size > 0 else 0,
                "is_audio": self._audio_extension_for(url, response) is not None,
            }

        except Exception as e:
            logger.error(f"Failed to get file info for {url}: {e}")
            return {"valid": False, "url": url, "error": str(e)}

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
