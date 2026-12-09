"""Tests for the CLI module (a thin wrapper over the pipeline).

Shared fixtures (``pipeline``, ``fake_demucs``, ``song``) are in conftest.py.
"""

from click.testing import CliRunner

import pytest

from music_stem_separator.cli import main


class TestCLI:
    """Test cases for the CLI interface."""

    def test_cli_help(self):
        """Test CLI help output."""
        result = CliRunner().invoke(main, ["--help"])

        assert result.exit_code == 0
        assert "Music Stem Separator" in result.output
        assert "INPUT" in result.output

    def test_cli_version(self):
        """Test CLI version output."""
        result = CliRunner().invoke(main, ["--version"])

        assert result.exit_code == 0
        assert "0.1.0" in result.output

    def test_cli_local_file_basic(self, pipeline):
        result = CliRunner().invoke(main, ["/tmp/test.mp3"])

        assert result.exit_code == 0
        assert "completed successfully" in result.output

    def test_cli_spotify_url(self, pipeline):
        result = CliRunner().invoke(main, ["https://open.spotify.com/track/123"])

        assert result.exit_code == 0
        process_input = pipeline.input_processor.return_value.process_input
        assert process_input.call_args.args[0] == "https://open.spotify.com/track/123"

    def test_cli_invalid_input(self, pipeline):
        pipeline.input_processor.return_value.process_input.return_value = {
            "success": False,
            "error": "Invalid input",
        }

        result = CliRunner().invoke(main, ["invalid_input"])

        assert result.exit_code == 1
        assert "Invalid input" in result.output

    def test_cli_with_model_option(self, pipeline):
        result = CliRunner().invoke(main, ["/tmp/test.mp3", "--model", "htdemucs_ft"])

        assert result.exit_code == 0
        kwargs = pipeline.separator.call_args.kwargs
        assert kwargs["model_name"] == "htdemucs_ft"
        assert kwargs["device"] is None
        assert kwargs["timeout"] == 1800

    def test_cli_with_output_option(self, pipeline):
        result = CliRunner().invoke(
            main, ["/tmp/test.mp3", "--output", "/custom/output"]
        )

        assert result.exit_code == 0
        pipeline.output_manager.assert_called_with("/custom/output")

    def test_cli_verbose_mode(self, pipeline):
        pipeline.input_processor.return_value.process_input.return_value = {
            "success": False,
            "error": "Test error",
        }

        result = CliRunner().invoke(main, ["/tmp/test.mp3", "--verbose"])

        assert result.exit_code == 1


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

    def test_progress_is_shown_for_each_stage(self, pipeline):
        result = CliRunner().invoke(main, ["/tmp/test.mp3", "--enhance"])

        assert result.exit_code == 0
        for line in (
            "🔍 Processing input...",
            "✅ Input processed: local_file",
            "🤖 Separating stems using htdemucs on cpu...",
            "✅ Stem separation completed",
            "🎛️  Enhancing audio quality...",
            "✅ Audio enhancement completed",
            "📁 Organizing output files...",
        ):
            assert line in result.output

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
        assert "⚠️  Audio enhancement failed" in result.output
        assert result.output.count("vocals: disk full") == 1


class TestCLIEndToEnd:
    """The CLI with real components; only the model is replaced."""

    def test_cli_end_to_end(self, fake_demucs, song, tmp_path):
        output_dir = tmp_path / "out"

        result = CliRunner().invoke(main, [str(song), "-o", str(output_dir)])

        assert result.exit_code == 0, result.output
        assert "completed successfully" in result.output
        assert "Total Files: 4" in result.output

    def test_demucs_progress_reaches_stderr(self, fake_demucs, song, tmp_path):
        """The CLI forwards Demucs' progress bar to the terminal."""
        result = CliRunner().invoke(main, [str(song), "-o", str(tmp_path / "out")])

        assert result.exit_code == 0, result.output
        assert "100%|" in result.stderr
        assert "100%|" not in result.stdout
