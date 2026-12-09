"""Tests for the core separator module.

The Demucs model itself is not run here (see tests/test_integration.py for
that). Instead the command the separator launches is swapped for a small real
Python subprocess, so process handling, stderr capture, timeouts and stem
discovery are exercised for real rather than through a mocked ``subprocess``.
"""

import sys
import time

import pytest
import torch

from music_stem_separator.separator import StemSeparator


def _fake_demucs(separator, monkeypatch, script: str) -> None:
    """Make the separator launch ``script`` instead of Demucs."""
    monkeypatch.setattr(
        separator, "_build_command", lambda *args: [sys.executable, "-c", script]
    )


def _write_stems_script(output_dir, track_name, stems) -> str:
    """Script that writes empty stem files where Demucs would put them."""
    return (
        "import pathlib, sys\n"
        f"d = pathlib.Path({str(output_dir)!r}) / 'htdemucs' / {track_name!r}\n"
        "d.mkdir(parents=True)\n"
        f"[(d / (s + '.wav')).write_bytes(b'RIFF') for s in {list(stems)!r}]\n"
        "sys.stderr.write('  0%|          | 0/5\\r100%|##########| 5/5\\n')\n"
    )


@pytest.fixture
def audio_file(tmp_path):
    path = tmp_path / "test.mp3"
    path.write_bytes(b"fake audio")
    return path


class TestStemSeparator:
    """Test cases for the StemSeparator class."""

    def test_separator_initialization_explicit_device(self):
        """An explicit device is used as given."""
        separator = StemSeparator(model_name="htdemucs_ft", device="cuda")
        assert separator.model_name == "htdemucs_ft"
        assert separator.device == "cuda"

    @pytest.mark.parametrize(
        "cuda, mps, expected",
        [
            (True, True, "cuda"),
            (False, True, "mps"),
            (False, False, "cpu"),
        ],
    )
    def test_device_auto_detection(self, monkeypatch, cuda, mps, expected):
        """Auto-detect prefers CUDA, then Apple Silicon (MPS), then CPU."""
        monkeypatch.setattr(torch.cuda, "is_available", lambda: cuda)
        monkeypatch.setattr(torch.backends.mps, "is_available", lambda: mps)

        assert StemSeparator().device == expected

    def test_supported_formats(self):
        """Test that separator supports expected audio formats."""
        separator = StemSeparator(device="cpu")
        expected_formats = [".mp3", ".wav", ".flac", ".m4a"]
        assert all(fmt in separator.supported_formats for fmt in expected_formats)

    def test_is_supported_format(self):
        """Test format validation."""
        separator = StemSeparator(device="cpu")
        assert separator.is_supported_format("test.mp3")
        assert separator.is_supported_format("test.WAV")
        assert not separator.is_supported_format("test.txt")
        assert not separator.is_supported_format("test.wma")
        assert not separator.is_supported_format("test")

    def test_build_command(self, audio_file, tmp_path):
        """Demucs is launched as a module of the current interpreter."""
        separator = StemSeparator(model_name="htdemucs_6s", device="cpu")

        cmd = separator._build_command(audio_file, tmp_path / "out")

        assert cmd[:3] == [sys.executable, "-m", "demucs.separate"]
        assert cmd[cmd.index("--name") + 1] == "htdemucs_6s"
        assert cmd[cmd.index("--device") + 1] == "cpu"
        assert cmd[cmd.index("--out") + 1] == str(tmp_path / "out")
        assert cmd[-1] == str(audio_file)

    def test_separate_stems_success(self, audio_file, tmp_path, monkeypatch):
        """Stems written by the subprocess are discovered and returned."""
        separator = StemSeparator(device="cpu")
        output_dir = tmp_path / "output"
        _fake_demucs(
            separator,
            monkeypatch,
            _write_stems_script(output_dir, "test", ["drums", "vocals", "piano"]),
        )

        result = separator.separate_stems(str(audio_file), str(output_dir))

        assert result["success"] is True
        assert sorted(result["stems"]) == ["drums", "piano", "vocals"]
        assert all(path.exists() for path in result["stems"].values())
        assert result["model_used"] == "htdemucs"
        assert result["device_used"] == "cpu"

    def test_separate_stems_failure_reports_error_without_progress_noise(
        self, audio_file, tmp_path, monkeypatch
    ):
        """A non-zero exit surfaces the error text, not the progress bars."""
        separator = StemSeparator(device="cpu")
        script = (
            "import sys\n"
            "sys.stderr.write('  3%|3         | 5.85/175.5 [00:01<00:30]\\r')\n"
            "sys.stderr.write(' 50%|#####     | 87.7/175.5 [00:10<00:10]\\r\\n')\n"
            "sys.stderr.write('RuntimeError: boom\\n')\n"
            "sys.exit(1)\n"
        )
        _fake_demucs(separator, monkeypatch, script)

        result = separator.separate_stems(str(audio_file), str(tmp_path / "out"))

        assert result["success"] is False
        assert "boom" in result["error"]
        assert "%|" not in result["error"]

    def test_separate_stems_no_output_is_failure(
        self, audio_file, tmp_path, monkeypatch
    ):
        """Exit code 0 with no stem files is still a failure."""
        separator = StemSeparator(device="cpu")
        _fake_demucs(separator, monkeypatch, "pass")

        result = separator.separate_stems(str(audio_file), str(tmp_path / "out"))

        assert result["success"] is False
        assert "no stem files" in result["error"]

    def test_separate_stems_timeout_kills_process(
        self, audio_file, tmp_path, monkeypatch
    ):
        """A hung run is killed at the timeout instead of blocking forever."""
        separator = StemSeparator(device="cpu", timeout=1)
        _fake_demucs(separator, monkeypatch, "import time; time.sleep(60)")

        started = time.monotonic()
        result = separator.separate_stems(str(audio_file), str(tmp_path / "out"))

        assert result["success"] is False
        assert "timed out after 1s" in result["error"]
        assert time.monotonic() - started < 15

    def test_separate_stems_forwards_progress_to_callback(
        self, audio_file, tmp_path, monkeypatch, capsys
    ):
        """Demucs' progress output goes to the callback, not the terminal."""
        chunks = []
        separator = StemSeparator(device="cpu", output_callback=chunks.append)
        output_dir = tmp_path / "output"
        _fake_demucs(
            separator, monkeypatch, _write_stems_script(output_dir, "test", ["drums"])
        )

        result = separator.separate_stems(str(audio_file), str(output_dir))

        assert result["success"] is True
        assert "100%|" in "".join(chunks)
        assert capsys.readouterr().err == ""

    def test_separate_stems_hides_progress_by_default(
        self, audio_file, tmp_path, monkeypatch, capsys
    ):
        """Without a callback nothing is written to the terminal."""
        separator = StemSeparator(device="cpu")
        output_dir = tmp_path / "output"
        _fake_demucs(
            separator, monkeypatch, _write_stems_script(output_dir, "test", ["drums"])
        )

        separator.separate_stems(str(audio_file), str(output_dir))

        assert capsys.readouterr().err == ""

    def test_failing_callback_does_not_stall_demucs(
        self, audio_file, tmp_path, monkeypatch
    ):
        """If the callback raises, stderr is still drained so Demucs can't
        block on a full pipe; the run completes and the error is logged."""

        def explode(text):
            raise ValueError("host bug")

        separator = StemSeparator(device="cpu", timeout=20, output_callback=explode)
        output_dir = tmp_path / "output"
        script = (
            "import sys\n"
            # Far more than a pipe buffer (64 KiB) of progress output.
            "for _ in range(5000): sys.stderr.write('x' * 100 + '\\r')\n"
            + _write_stems_script(output_dir, "test", ["drums"])
        )
        _fake_demucs(separator, monkeypatch, script)

        result = separator.separate_stems(str(audio_file), str(output_dir))

        assert result["success"] is True, result.get("error")

    def test_separate_stems_missing_file(self, tmp_path):
        """A missing input file is reported, not raised."""
        separator = StemSeparator(device="cpu")

        result = separator.separate_stems(tmp_path / "nope.mp3", tmp_path / "out")

        assert result["success"] is False
        assert "not found" in result["error"]

    def test_separate_stems_unsupported_format(self, tmp_path):
        """An unsupported extension is rejected before Demucs is launched."""
        separator = StemSeparator(device="cpu")
        text_file = tmp_path / "notes.txt"
        text_file.write_text("hello")

        result = separator.separate_stems(text_file, tmp_path / "out")

        assert result["success"] is False
        assert "Unsupported audio format" in result["error"]

    def test_get_stem_paths(self):
        """Test stem file path generation."""
        separator = StemSeparator(device="cpu")

        paths = separator.get_stem_paths("/tmp/output", "test_song")

        expected_stems = ["drums", "bass", "vocals", "other"]
        assert all(stem in paths for stem in expected_stems)
        assert all("test_song" in str(path) for path in paths.values())
        assert all(str(path).endswith(".wav") for path in paths.values())

    def test_get_available_models(self):
        """The model list includes the default and the 6-stem model."""
        models = StemSeparator(device="cpu").get_available_models()

        assert "htdemucs" in models
        assert "htdemucs_6s" in models
        assert models == list(StemSeparator.AVAILABLE_MODELS)
