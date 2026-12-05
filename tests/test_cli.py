"""Tests for the CLI module."""

import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import pytest
import soundfile as sf
from click.testing import CliRunner

from music_stem_separator.cli import main, process_track
from music_stem_separator.separator import StemSeparator


def _configure_output_manager(mock_output_manager, stems=None):
    """Configure an OutputManager mock so process_track runs end-to-end."""
    stems = stems or {"drums": "/tmp/drums.wav"}
    mock_output = Mock()
    mock_output_manager.return_value = mock_output

    output_structure = {
        "track_dir": "/tmp/output/track",
        "stems_dir": "/tmp/output/track/stems",
        "track_name": "track",
    }
    organized_files = {name: f"/tmp/output/track/stems/{name}.wav" for name in stems}

    mock_output.organize_stem_files.return_value = {
        "success": True,
        "organized_files": organized_files,
        "output_structure": output_structure,
    }
    mock_output.generate_metadata.return_value = {"track_name": "track"}
    mock_output.save_metadata.return_value = {"success": True}
    mock_output.create_summary_report.return_value = "Test report"
    mock_output.get_output_summary.return_value = {
        "track_directory": output_structure["track_dir"],
        "total_files": len(organized_files),
        "total_size_mb": 1.0,
    }
    return mock_output


class TestCLI:
    """Test cases for the CLI interface."""

    def test_cli_help(self):
        """Test CLI help output."""
        runner = CliRunner()
        result = runner.invoke(main, ["--help"])

        assert result.exit_code == 0
        assert "Music Stem Separator" in result.output
        assert "INPUT" in result.output

    def test_cli_version(self):
        """Test CLI version output."""
        runner = CliRunner()
        result = runner.invoke(main, ["--version"])

        assert result.exit_code == 0
        assert "0.1.0" in result.output

    @patch("music_stem_separator.cli.InputProcessor")
    @patch("music_stem_separator.cli.StemSeparator")
    @patch("music_stem_separator.cli.StemProcessor")
    @patch("music_stem_separator.cli.OutputManager")
    def test_cli_local_file_basic(
        self,
        mock_output_manager,
        mock_stem_processor,
        mock_separator,
        mock_input_processor,
    ):
        """Test CLI with local file input."""
        runner = CliRunner()

        mock_input_processor.return_value.process_input.return_value = {
            "success": True,
            "input_type": "local_file",
            "audio_file": "/tmp/test.mp3",
        }
        mock_separator.return_value.separate_stems.return_value = {
            "success": True,
            "stems": {"drums": "/tmp/drums.wav", "vocals": "/tmp/vocals.wav"},
        }
        mock_stem_processor.return_value.process_stem_files.return_value = {
            "success": True,
            "processed_stems": {},
        }
        _configure_output_manager(
            mock_output_manager,
            stems={"drums": "x", "vocals": "x"},
        )

        result = runner.invoke(main, ["/tmp/test.mp3"])

        assert result.exit_code == 0

    @patch("music_stem_separator.cli.InputProcessor")
    @patch("music_stem_separator.cli.StemSeparator")
    @patch("music_stem_separator.cli.StemProcessor")
    @patch("music_stem_separator.cli.OutputManager")
    def test_cli_spotify_url(
        self,
        mock_output_manager,
        mock_stem_processor,
        mock_separator,
        mock_input_processor,
    ):
        """Test CLI with Spotify URL."""
        runner = CliRunner()

        mock_input_processor.return_value.process_input.return_value = {
            "success": True,
            "input_type": "spotify_url",
            "audio_file": "/tmp/downloaded.mp3",
        }
        mock_separator.return_value.separate_stems.return_value = {
            "success": True,
            "stems": {"drums": "/tmp/drums.wav"},
        }
        mock_stem_processor.return_value.process_stem_files.return_value = {
            "success": True,
            "processed_stems": {},
        }
        _configure_output_manager(mock_output_manager)

        result = runner.invoke(main, ["https://open.spotify.com/track/123"])

        assert result.exit_code == 0

    def test_cli_invalid_input(self):
        """Test CLI with invalid input."""
        runner = CliRunner()

        with patch("music_stem_separator.cli.InputProcessor") as mock_input_processor:
            mock_input_processor.return_value.process_input.return_value = {
                "success": False,
                "error": "Invalid input",
            }

            result = runner.invoke(main, ["invalid_input"])

            assert result.exit_code == 1
            assert "Invalid input" in result.output

    @patch("music_stem_separator.cli.InputProcessor")
    @patch("music_stem_separator.cli.StemSeparator")
    @patch("music_stem_separator.cli.StemProcessor")
    @patch("music_stem_separator.cli.OutputManager")
    def test_cli_with_model_option(
        self,
        mock_output_manager,
        mock_stem_processor,
        mock_separator,
        mock_input_processor,
    ):
        """Test CLI with custom model option."""
        runner = CliRunner()

        mock_input_processor.return_value.process_input.return_value = {
            "success": True,
            "input_type": "local_file",
            "audio_file": "/tmp/test.mp3",
        }
        mock_separator.return_value.separate_stems.return_value = {
            "success": True,
            "stems": {"drums": "/tmp/drums.wav"},
        }
        mock_stem_processor.return_value.process_stem_files.return_value = {
            "success": True,
            "processed_stems": {},
        }
        _configure_output_manager(mock_output_manager)

        result = runner.invoke(main, ["/tmp/test.mp3", "--model", "htdemucs_ft"])

        assert result.exit_code == 0
        mock_separator.assert_called_with(
            model_name="htdemucs_ft", device=None, timeout=1800, show_progress=True
        )

    @patch("music_stem_separator.cli.InputProcessor")
    @patch("music_stem_separator.cli.StemSeparator")
    @patch("music_stem_separator.cli.StemProcessor")
    @patch("music_stem_separator.cli.OutputManager")
    def test_cli_with_output_option(
        self,
        mock_output_manager,
        mock_stem_processor,
        mock_separator,
        mock_input_processor,
    ):
        """Test CLI with custom output directory."""
        runner = CliRunner()

        mock_input_processor.return_value.process_input.return_value = {
            "success": True,
            "input_type": "local_file",
            "audio_file": "/tmp/test.mp3",
        }
        mock_separator.return_value.separate_stems.return_value = {
            "success": True,
            "stems": {"drums": "/tmp/drums.wav"},
        }
        mock_stem_processor.return_value.process_stem_files.return_value = {
            "success": True,
            "processed_stems": {},
        }
        _configure_output_manager(mock_output_manager)

        result = runner.invoke(main, ["/tmp/test.mp3", "--output", "/custom/output"])

        assert result.exit_code == 0
        mock_output_manager.assert_called_with("/custom/output")

    @patch("music_stem_separator.cli.InputProcessor")
    @patch("music_stem_separator.cli.StemSeparator")
    @patch("music_stem_separator.cli.StemProcessor")
    @patch("music_stem_separator.cli.OutputManager")
    def test_cli_no_enhancement(
        self,
        mock_output_manager,
        mock_stem_processor,
        mock_separator,
        mock_input_processor,
    ):
        """Test CLI with enhancement disabled."""
        runner = CliRunner()

        mock_input_processor.return_value.process_input.return_value = {
            "success": True,
            "input_type": "local_file",
            "audio_file": "/tmp/test.mp3",
        }
        mock_separator.return_value.separate_stems.return_value = {
            "success": True,
            "stems": {"drums": "/tmp/drums.wav"},
        }
        _configure_output_manager(mock_output_manager)

        result = runner.invoke(main, ["/tmp/test.mp3", "--no-enhance"])

        assert result.exit_code == 0
        # With enhancement disabled, the StemProcessor stage is skipped entirely.
        mock_stem_processor.assert_not_called()

    def test_cli_verbose_mode(self):
        """Test CLI verbose mode."""
        runner = CliRunner()

        with patch("music_stem_separator.cli.InputProcessor") as mock_input_processor:
            mock_input_processor.return_value.process_input.return_value = {
                "success": False,
                "error": "Test error",
            }

            result = runner.invoke(main, ["/tmp/test.mp3", "--verbose"])

            assert result.exit_code == 1

    @patch("music_stem_separator.cli.InputProcessor")
    @patch("music_stem_separator.cli.StemSeparator")
    @patch("music_stem_separator.cli.StemProcessor")
    @patch("music_stem_separator.cli.OutputManager")
    def test_process_track_function(
        self,
        mock_output_manager,
        mock_stem_processor,
        mock_separator,
        mock_input_processor,
    ):
        """Test the process_track function directly."""
        mock_input_processor.return_value.process_input.return_value = {
            "success": True,
            "input_type": "local_file",
            "audio_file": "/tmp/test.mp3",
        }
        mock_separator.return_value.separate_stems.return_value = {
            "success": True,
            "stems": {"drums": "/tmp/drums.wav"},
            "track_name": "test_song",
        }
        mock_stem_processor.return_value.process_stem_files.return_value = {
            "success": True,
            "processed_stems": {},
        }
        _configure_output_manager(mock_output_manager)

        result = process_track(
            input_path="/tmp/test.mp3",
            output_dir="/tmp/output",
            model_name="htdemucs",
            device=None,
            enable_enhancement=True,
            verbose=False,
        )

        assert result["success"] is True
        assert result["enhancement_applied"] is True


PIPELINE_PATCHES = (
    "music_stem_separator.cli.OutputManager",
    "music_stem_separator.cli.StemProcessor",
    "music_stem_separator.cli.StemSeparator",
    "music_stem_separator.cli.InputProcessor",
)


@pytest.fixture
def pipeline():
    """Patch the four pipeline stages with mocks that succeed."""
    patchers = [patch(target) for target in PIPELINE_PATCHES]
    output_manager, stem_processor, separator, input_processor = [
        patcher.start() for patcher in patchers
    ]
    # Class constants used by the CLI option definitions/defaults must stay real.
    separator.DEFAULT_TIMEOUT_SECONDS = StemSeparator.DEFAULT_TIMEOUT_SECONDS

    input_processor.return_value.process_input.return_value = {
        "success": True,
        "input_type": "local_file",
        "audio_file": "/tmp/test.mp3",
        "source": "/tmp/test.mp3",
    }
    separator.return_value.separate_stems.return_value = {
        "success": True,
        "stems": {"drums": "/tmp/drums.wav"},
    }
    stem_processor.return_value.process_stem_files.return_value = {
        "success": True,
        "processed_stems": {},
    }
    mocks = Mock(
        output_manager=output_manager,
        stem_processor=stem_processor,
        separator=separator,
        input_processor=input_processor,
        output=_configure_output_manager(output_manager),
    )
    try:
        yield mocks
    finally:
        for patcher in patchers:
            patcher.stop()


class TestCLIOptions:
    """Option parsing and validation."""

    def test_enhancement_is_off_by_default(self, pipeline):
        """Stems are left exactly as separated unless --enhance is given."""
        result = CliRunner().invoke(main, ["/tmp/test.mp3"])

        assert result.exit_code == 0
        pipeline.stem_processor.assert_not_called()

    def test_enhance_flag_enables_enhancement(self, pipeline):
        result = CliRunner().invoke(main, ["/tmp/test.mp3", "--enhance"])

        assert result.exit_code == 0
        pipeline.stem_processor.return_value.process_stem_files.assert_called_once()

    def test_no_enhance_flag_still_accepted(self, pipeline):
        """--no-enhance was the old opt-out; it must not break scripts."""
        result = CliRunner().invoke(main, ["/tmp/test.mp3", "--no-enhance"])

        assert result.exit_code == 0
        pipeline.stem_processor.assert_not_called()

    @pytest.mark.parametrize(
        "args",
        [
            ["--device", "gpu"],
            ["--model", "htdemucs_typo"],
            ["--timeout", "0"],
            ["--timeout", "-5"],
        ],
    )
    def test_invalid_option_values_are_rejected(self, pipeline, args):
        """Typos fail fast with a usage error instead of minutes later."""
        result = CliRunner().invoke(main, ["/tmp/test.mp3", *args])

        assert result.exit_code == 2
        pipeline.input_processor.assert_not_called()

    def test_device_option_passed_through(self, pipeline):
        result = CliRunner().invoke(main, ["/tmp/test.mp3", "--device", "mps"])

        assert result.exit_code == 0
        assert pipeline.separator.call_args.kwargs["device"] == "mps"


class TestCLIOutput:
    """What the user sees."""

    def test_error_is_printed_once(self, pipeline):
        """Regression: failures were logged and echoed, appearing twice."""
        pipeline.separator.return_value.separate_stems.return_value = {
            "success": False,
            "error": "model exploded",
        }

        result = CliRunner().invoke(main, ["/tmp/test.mp3"])

        assert result.exit_code == 1
        assert result.output.count("model exploded") == 1

    def test_info_logs_are_not_shown_by_default(self):
        """Regression: internal INFO logs ("Initialized InputProcessor") were
        mixed into normal output."""
        result = CliRunner().invoke(main, ["definitely_missing_file.mp3"])

        assert result.exit_code == 1
        assert "File not found" in result.output
        assert "Initialized" not in result.output

    def test_verbose_shows_traceback_for_pipeline_errors(self, pipeline):
        """Regression: -v never showed a traceback for pipeline failures."""
        pipeline.separator.return_value.separate_stems.side_effect = RuntimeError(
            "kaboom"
        )

        result = CliRunner().invoke(main, ["/tmp/test.mp3", "--verbose"])

        assert result.exit_code == 1
        assert "Traceback" in result.output
        assert "kaboom" in result.output

    def test_no_traceback_without_verbose(self, pipeline):
        pipeline.separator.return_value.separate_stems.side_effect = RuntimeError(
            "kaboom"
        )

        result = CliRunner().invoke(main, ["/tmp/test.mp3"])

        assert result.exit_code == 1
        assert "kaboom" in result.output
        assert "Traceback" not in result.output

    def test_spotify_match_is_shown(self, pipeline):
        """The matched recording is shown so a wrong match is not silent."""
        pipeline.input_processor.return_value.process_input.return_value = {
            "success": True,
            "input_type": "spotify_url",
            "audio_file": "/tmp/Artist - Title.mp3",
            "source": "https://open.spotify.com/track/abc",
            "matched_title": "Artist - Title (Live)",
            "matched_source": "https://yt.example/x",
        }

        result = CliRunner().invoke(main, ["https://open.spotify.com/track/abc"])

        assert result.exit_code == 0
        assert "Artist - Title (Live)" in result.output
        assert "https://yt.example/x" in result.output

    def test_enhancement_failure_explains_why(self, pipeline):
        pipeline.stem_processor.return_value.process_stem_files.return_value = {
            "success": False,
            "processed_stems": {},
            "failed_stems": {"vocals": {"error": "disk full"}},
        }

        result = CliRunner().invoke(main, ["/tmp/test.mp3", "--enhance"])

        assert result.exit_code == 0
        assert "vocals: disk full" in result.output


class TestProcessTrack:
    """The pipeline orchestrator."""

    def test_separator_shows_progress(self, pipeline):
        process_track("/tmp/test.mp3", "/tmp/output")

        assert pipeline.separator.call_args.kwargs["show_progress"] is True

    def test_source_info_reaches_metadata_and_report(self, pipeline):
        process_track("/tmp/test.mp3", "/tmp/output")

        input_result = pipeline.input_processor.return_value.process_input.return_value
        metadata_call = pipeline.output.generate_metadata.call_args
        report_call = pipeline.output.create_summary_report.call_args
        assert metadata_call.kwargs["source_info"] == input_result
        assert report_call.kwargs["source_info"] == input_result

    def test_working_files_live_outside_output_dir(self, pipeline, tmp_path):
        """Regression: <output>/temp, temp_stems and temp_processed were used
        as working directories and then deleted, destroying any user folder
        with one of those names."""
        output_dir = tmp_path / "out"
        user_file = output_dir / "temp" / "keep.txt"
        user_file.parent.mkdir(parents=True)
        user_file.write_text("mine")

        result = process_track(
            "/tmp/test.mp3", str(output_dir), enable_enhancement=True
        )

        assert result["success"] is True
        assert user_file.read_text() == "mine"
        used = [
            pipeline.input_processor.return_value.process_input.call_args.kwargs[
                "temp_dir"
            ],
            pipeline.separator.return_value.separate_stems.call_args.args[1],
            pipeline.stem_processor.return_value.process_stem_files.call_args.args[1],
        ]
        for path in used:
            assert output_dir not in Path(path).parents

    def test_working_directory_is_removed(self, pipeline):
        process_track("/tmp/test.mp3", "/tmp/output")

        work_dir = Path(
            pipeline.input_processor.return_value.process_input.call_args.kwargs[
                "temp_dir"
            ]
        ).parent
        assert not work_dir.exists()

    def test_working_directory_is_removed_on_failure(self, pipeline):
        pipeline.separator.return_value.separate_stems.side_effect = RuntimeError("x")

        result = process_track("/tmp/test.mp3", "/tmp/output")

        work_dir = Path(
            pipeline.input_processor.return_value.process_input.call_args.kwargs[
                "temp_dir"
            ]
        ).parent
        assert result["success"] is False
        assert not work_dir.exists()

    def test_concurrent_runs_get_separate_working_directories(self, pipeline):
        process_track("/tmp/test.mp3", "/tmp/output")
        first = pipeline.input_processor.return_value.process_input.call_args.kwargs
        process_track("/tmp/test.mp3", "/tmp/output")
        second = pipeline.input_processor.return_value.process_input.call_args.kwargs

        assert first["temp_dir"] != second["temp_dir"]


# A stand-in for Demucs: writes real stereo WAV stems where Demucs would.
# argv: output_dir, model_name, track_name
FAKE_DEMUCS = """
import sys, pathlib
import numpy as np, soundfile as sf
out = pathlib.Path(sys.argv[1]) / sys.argv[2] / sys.argv[3]
out.mkdir(parents=True)
t = np.arange(44100) / 44100
for i, (stem, amp) in enumerate([("vocals", 0.5), ("drums", 0.25), ("bass", 0.1), ("other", 0.05)]):
    left = amp * np.sin(2 * np.pi * 220 * (i + 1) * t)
    right = amp * np.sin(2 * np.pi * 330 * (i + 1) * t)
    sf.write(str(out / (stem + ".wav")), np.stack([left, right], axis=1), 44100)
"""


@pytest.fixture
def fake_demucs(monkeypatch):
    """Run FAKE_DEMUCS in place of the real model (real subprocess, real files)."""

    def build(self, audio_file, output_dir):
        return [
            sys.executable,
            "-c",
            FAKE_DEMUCS,
            str(output_dir),
            self.model_name,
            audio_file.stem,
        ]

    monkeypatch.setattr(StemSeparator, "_build_command", build)


@pytest.fixture
def song(tmp_path):
    """A real stereo WAV to feed the pipeline."""
    path = tmp_path / "in" / "My Song.wav"
    path.parent.mkdir()
    sf.write(str(path), np.zeros((44100, 2), dtype=np.float32), 44100)
    return path


class TestPipelineEndToEnd:
    """The whole pipeline with real components; only the model is replaced."""

    @pytest.mark.parametrize("enhance", [False, True])
    def test_stems_are_stereo_and_keep_relative_levels(
        self, fake_demucs, song, tmp_path, enhance
    ):
        output_dir = tmp_path / "out"

        result = process_track(str(song), str(output_dir), enable_enhancement=enhance)

        assert result["success"] is True, result.get("error")
        assert result["enhancement_applied"] is enhance
        stems_dir = output_dir / "My Song" / "stems"
        peaks = {}
        for stem in ("vocals", "drums", "bass", "other"):
            data, sr = sf.read(str(stems_dir / f"My Song_{stem}.wav"))
            assert sr == 44100
            assert data.shape == (44100, 2), f"{stem} is not stereo"
            peaks[stem] = float(np.max(np.abs(data)))
        # Levels relative to each other survive (10:1 vocals to other).
        assert peaks["vocals"] / peaks["other"] == pytest.approx(10, rel=0.1)
        assert peaks["vocals"] == pytest.approx(0.5, rel=0.25)

    def test_metadata_is_valid_and_points_at_real_files(
        self, fake_demucs, song, tmp_path
    ):
        output_dir = tmp_path / "out"

        result = process_track(str(song), str(output_dir), enable_enhancement=True)

        assert result["success"] is True, result.get("error")
        metadata = json.loads((output_dir / "My Song" / "metadata.json").read_text())
        assert metadata["source"] == str(song)
        assert metadata["input_type"] == "local_file"
        assert metadata["processing_applied"] is True
        assert metadata["processing_settings"]["sample_rate"] == 44100
        assert sorted(metadata["stems"]) == ["bass", "drums", "other", "vocals"]
        for stem in metadata["stems"].values():
            assert Path(stem["file_path"]).exists()

    def test_output_dir_contains_only_the_track(self, fake_demucs, song, tmp_path):
        """No working directories are left behind in the output directory."""
        output_dir = tmp_path / "out"

        process_track(str(song), str(output_dir))

        assert [p.name for p in output_dir.iterdir()] == ["My Song"]

    def test_cli_end_to_end(self, fake_demucs, song, tmp_path):
        output_dir = tmp_path / "out"

        result = CliRunner().invoke(main, [str(song), "-o", str(output_dir)])

        assert result.exit_code == 0, result.output
        assert "completed successfully" in result.output
        assert "Total Files: 4" in result.output
