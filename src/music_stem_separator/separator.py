"""Core audio stem separation module using Demucs."""

import logging
import os
import re
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path
from typing import Callable, Deque, Dict, List, Optional, Tuple, Union

try:
    import torch
except ImportError as e:
    raise ImportError(f"Required dependencies not installed: {e}")

from .constants import SUPPORTED_AUDIO_FORMATS

logger = logging.getLogger(__name__)


class StemSeparator:
    """Core class for separating audio into stems using Demucs."""

    SUPPORTED_FORMATS = list(SUPPORTED_AUDIO_FORMATS)
    STEM_NAMES = ["drums", "bass", "vocals", "other"]
    # Pretrained models shipped with Demucs 4.
    AVAILABLE_MODELS = (
        "htdemucs",
        "htdemucs_ft",
        "htdemucs_6s",
        "hdemucs_mmi",
        "mdx",
        "mdx_extra",
        "mdx_q",
        "mdx_extra_q",
    )
    DEVICES = ("cpu", "cuda", "mps")
    # Default ceiling for a single Demucs run. Generous enough for CPU runs of a
    # full song, but bounded so a hung subprocess can't block forever.
    DEFAULT_TIMEOUT_SECONDS = 1800
    # How much of Demucs' stderr to keep for error reporting.
    _STDERR_TAIL_CHUNKS = 64
    _ERROR_TAIL_LINES = 15

    def __init__(
        self,
        model_name: str = "htdemucs",
        device: Optional[str] = None,
        timeout: int = DEFAULT_TIMEOUT_SECONDS,
        output_callback: Optional[Callable[[str], None]] = None,
    ):
        """
        Initialize the stem separator.

        Args:
            model_name: Demucs model to use (default: htdemucs)
            device: Device to run on ('cpu', 'cuda', 'mps'), or None to
                auto-detect
            timeout: Max seconds to allow the Demucs subprocess to run
            output_callback: Optional callable receiving Demucs' progress
                output (raw tqdm text) as it is produced. Nothing is
                written to the terminal; a CLI can pass a function that
                writes to stderr.
        """
        self.model_name = model_name
        self.device = device or self.detect_device()
        self.timeout = timeout
        self.output_callback = output_callback
        self.supported_formats = self.SUPPORTED_FORMATS

        logger.info(
            f"Initialized StemSeparator with model: {model_name}, device: {self.device}"
        )

    @staticmethod
    def detect_device() -> str:
        """
        Pick the fastest available device.

        Returns:
            'cuda' if available, else 'mps' (Apple Silicon GPU), else 'cpu'
        """
        if torch.cuda.is_available():
            return "cuda"
        if torch.backends.mps.is_available():
            return "mps"
        return "cpu"

    def is_supported_format(self, file_path: Union[str, Path]) -> bool:
        """
        Check if the file format is supported.

        Args:
            file_path: Path to the audio file

        Returns:
            True if format is supported, False otherwise
        """
        file_ext = Path(file_path).suffix.lower()
        return file_ext in self.supported_formats

    def _build_command(self, audio_file: Path, output_dir: Path) -> List[str]:
        """
        Build the Demucs command line.

        Args:
            audio_file: Input audio file
            output_dir: Directory Demucs should write stems under

        Returns:
            Command as an argument list
        """
        return [
            sys.executable,
            "-m",
            "demucs.separate",
            "--name",
            self.model_name,
            "--device",
            self.device,
            "--out",
            str(output_dir),
            str(audio_file),
        ]

    def _run_demucs(self, cmd: List[str]) -> Tuple[int, str]:
        """
        Run Demucs, optionally forwarding its progress, with a timeout.

        Demucs reports progress and errors on stderr. It is read as it is
        produced so the progress can be forwarded live; the tail is kept so a
        failure can be reported.

        Args:
            cmd: Command to run

        Returns:
            Tuple of (exit code, tail of stderr)

        Raises:
            RuntimeError: if the run exceeds the timeout
        """
        tail: Deque[str] = deque(maxlen=self._STDERR_TAIL_CHUNKS)
        # Library UserWarnings (e.g. torchaudio API notices) would otherwise be
        # printed in the middle of the progress bar. Respect an explicit
        # PYTHONWARNINGS if the user has set one.
        env = {"PYTHONWARNINGS": "ignore::UserWarning", **os.environ}
        process = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env
        )

        def pump_stderr() -> None:
            forward = self.output_callback
            for chunk in iter(lambda: process.stderr.read1(4096), b""):
                text = chunk.decode("utf-8", errors="replace")
                tail.append(text)
                if forward is not None:
                    try:
                        forward(text)
                    except Exception:
                        # Keep draining stderr: if this thread died, Demucs
                        # would block on a full pipe until the timeout.
                        logger.warning(
                            "Progress callback failed; no further progress "
                            "will be forwarded",
                            exc_info=True,
                        )
                        forward = None

        reader = threading.Thread(target=pump_stderr, daemon=True)
        reader.start()

        try:
            process.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.wait()
            raise RuntimeError(
                f"Demucs separation timed out after {self.timeout}s"
            ) from exc
        except BaseException:
            # e.g. Ctrl-C: don't leave Demucs running in the background.
            process.kill()
            process.wait()
            raise
        finally:
            reader.join(timeout=5)
            process.stderr.close()

        return process.returncode, "".join(tail)

    @classmethod
    def _summarise_stderr(cls, stderr: str) -> str:
        """
        Reduce Demucs' stderr to the lines that explain a failure.

        Args:
            stderr: Raw stderr text (progress bars and all)

        Returns:
            The last few non-progress lines
        """
        lines = [
            line.strip()
            for line in re.split(r"[\r\n]+", stderr)
            # tqdm progress bars look like " 50%|#####     | 87/175 [...]"
            if line.strip() and not re.match(r"^\s*\d+%\|", line)
        ]
        return "\n".join(lines[-cls._ERROR_TAIL_LINES :])

    def separate_stems(
        self, audio_file: Union[str, Path], output_dir: Union[str, Path]
    ) -> Dict:
        """
        Separate audio file into stems.

        Args:
            audio_file: Path to input audio file
            output_dir: Directory to save separated stems

        Returns:
            Dictionary with separation results and metadata
        """
        try:
            audio_file = Path(audio_file)
            output_dir = Path(output_dir)

            if not audio_file.exists():
                raise FileNotFoundError(f"Audio file not found: {audio_file}")

            if not self.is_supported_format(audio_file):
                raise ValueError(f"Unsupported audio format: {audio_file.suffix}")

            # Ensure output directory exists
            output_dir.mkdir(parents=True, exist_ok=True)

            logger.info(f"Separating stems for: {audio_file}")
            logger.info(f"Using model: {self.model_name}, device: {self.device}")

            returncode, stderr = self._run_demucs(
                self._build_command(audio_file, output_dir)
            )

            if returncode != 0:
                detail = self._summarise_stderr(stderr) or f"exit code {returncode}"
                raise RuntimeError(f"Demucs separation failed: {detail}")

            # Discover the stems Demucs actually produced (count/names vary by
            # model, e.g. htdemucs_6s adds piano/guitar) and confirm they exist.
            track_name = audio_file.stem
            stem_paths = self.discover_stems(output_dir, track_name)
            if not stem_paths:
                raise RuntimeError(
                    "Demucs reported success but no stem files were found in "
                    f"{output_dir / self.model_name / track_name}"
                )

            return {
                "success": True,
                "audio_file": str(audio_file),
                "output_dir": str(output_dir),
                "model_used": self.model_name,
                "device_used": self.device,
                "stems": stem_paths,
                "track_name": track_name,
            }

        except Exception as e:
            logger.error(f"Stem separation failed: {str(e)}")
            return {"success": False, "audio_file": str(audio_file), "error": str(e)}

    def get_stem_paths(
        self, output_dir: Union[str, Path], track_name: str
    ) -> Dict[str, Path]:
        """
        Generate expected paths for separated stem files.

        Args:
            output_dir: Output directory
            track_name: Name of the track (without extension)

        Returns:
            Dictionary mapping stem names to their file paths
        """
        output_dir = Path(output_dir)

        # Demucs creates a subdirectory with the model name
        model_output_dir = output_dir / self.model_name / track_name

        stem_paths = {}
        for stem_name in self.STEM_NAMES:
            stem_file = model_output_dir / f"{stem_name}.wav"
            stem_paths[stem_name] = stem_file

        return stem_paths

    def discover_stems(
        self, output_dir: Union[str, Path], track_name: str
    ) -> Dict[str, Path]:
        """
        Discover the stem files Demucs actually wrote for a track.

        Unlike get_stem_paths (which predicts the standard 4 stems), this inspects
        the output directory so models with a different number of stems are handled
        correctly.

        Args:
            output_dir: Output directory passed to Demucs
            track_name: Name of the track (without extension)

        Returns:
            Dictionary mapping stem names (file stem) to existing file paths
        """
        model_output_dir = Path(output_dir) / self.model_name / track_name

        if not model_output_dir.is_dir():
            return {}

        return {
            stem_file.stem: stem_file
            for stem_file in sorted(model_output_dir.glob("*.wav"))
        }

    def verify_stems_exist(self, stem_paths: Dict[str, Path]) -> Dict[str, bool]:
        """
        Verify that all expected stem files were created.

        Args:
            stem_paths: Dictionary of stem names to file paths

        Returns:
            Dictionary mapping stem names to existence status
        """
        return {stem: path.exists() for stem, path in stem_paths.items()}

    def get_available_models(self) -> List[str]:
        """
        Get list of available Demucs models.

        Returns:
            List of available model names
        """
        return list(self.AVAILABLE_MODELS)
