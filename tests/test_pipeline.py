"""Tests for the pipeline: the library entry point other programs call.

Shared fixtures (``pipeline``, ``fake_demucs``, ``song``) are in conftest.py.
"""

import json
import logging
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

import music_stem_separator
from music_stem_separator import (
    STAGE_ENHANCEMENT,
    STAGE_INPUT,
    STAGE_OUTPUT,
    STAGE_SEPARATION,
    STATUS_COMPLETED,
    STATUS_STARTED,
    STATUS_WARNING,
    ProgressEvent,
    process_track,
)


class TestProcessTrack:
    """The pipeline orchestrator."""

    def test_returns_result(self, pipeline):
        result = process_track(
            input_path="/tmp/test.mp3",
            output_dir="/tmp/output",
            model_name="htdemucs",
            device=None,
            enable_enhancement=True,
        )

        assert result["success"] is True
        assert result["enhancement_applied"] is True
        assert result["stems_separated"] == ["drums"]

    def test_source_info_reaches_metadata_and_report(self, pipeline):
        process_track("/tmp/test.mp3", "/tmp/output")

        input_result = pipeline.input_processor.return_value.process_input.return_value
        metadata_call = pipeline.output.generate_metadata.call_args
        report_call = pipeline.output.create_summary_report.call_args
        assert metadata_call.kwargs["source_info"] == input_result
        assert report_call.kwargs["source_info"] == input_result

    def test_separation_output_callback_is_passed_to_separator(self, pipeline):
        def sink(text):
            pass

        process_track("/tmp/test.mp3", "/tmp/output", on_separation_output=sink)

        assert pipeline.separator.call_args.kwargs["output_callback"] is sink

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


class TestProgressReporting:
    """How a host application follows a run."""

    def test_events_cover_every_stage_in_order(self, pipeline):
        events = []

        process_track(
            "/tmp/test.mp3",
            "/tmp/output",
            enable_enhancement=True,
            on_progress=events.append,
        )

        assert all(isinstance(event, ProgressEvent) for event in events)
        assert [(e.stage, e.status) for e in events] == [
            (STAGE_INPUT, STATUS_STARTED),
            (STAGE_INPUT, STATUS_COMPLETED),
            (STAGE_SEPARATION, STATUS_STARTED),
            (STAGE_SEPARATION, STATUS_COMPLETED),
            (STAGE_ENHANCEMENT, STATUS_STARTED),
            (STAGE_ENHANCEMENT, STATUS_COMPLETED),
            (STAGE_OUTPUT, STATUS_STARTED),
        ]

    def test_enhancement_failure_is_a_warning(self, pipeline):
        pipeline.stem_processor.return_value.process_stem_files.return_value = {
            "success": False,
            "processed_stems": {},
            "failed_stems": {"vocals": {"error": "disk full"}},
        }
        events = []

        result = process_track(
            "/tmp/test.mp3",
            "/tmp/output",
            enable_enhancement=True,
            on_progress=events.append,
        )

        warnings = [e for e in events if e.status == STATUS_WARNING]
        assert result["success"] is True
        assert len(warnings) == 1
        assert warnings[0].stage == STAGE_ENHANCEMENT
        assert "vocals: disk full" in warnings[0].message

    def test_spotify_match_is_reported(self, pipeline):
        pipeline.input_processor.return_value.process_input.return_value = {
            "success": True,
            "input_type": "spotify_url",
            "audio_file": "/tmp/Artist - Title.mp3",
            "matched_title": "Artist - Title (Live)",
            "matched_source": "https://yt.example/x",
        }
        events = []

        process_track(
            "https://open.spotify.com/track/abc", "/tmp/out", on_progress=events.append
        )

        input_done = [e for e in events if e.stage == STAGE_INPUT][-1]
        assert "Artist - Title (Live)" in input_done.message
        assert "https://yt.example/x" in input_done.message

    def test_callback_error_fails_the_run_and_cleans_up(self, pipeline):
        def explode(event):
            raise ValueError("host bug")

        result = process_track("/tmp/test.mp3", "/tmp/output", on_progress=explode)

        assert result == {"success": False, "error": "host bug"}

    def test_events_are_logged(self, pipeline, caplog):
        with caplog.at_level(logging.INFO, logger="music_stem_separator.pipeline"):
            process_track("/tmp/test.mp3", "/tmp/output")

        assert "[separation] Stem separation completed" in caplog.text

    def test_failure_traceback_is_logged(self, pipeline, caplog):
        pipeline.separator.return_value.separate_stems.side_effect = RuntimeError(
            "kaboom"
        )

        with caplog.at_level(logging.ERROR, logger="music_stem_separator.pipeline"):
            result = process_track("/tmp/test.mp3", "/tmp/output")

        assert result["error"] == "kaboom"
        assert caplog.records[-1].exc_info is not None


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

    def test_library_writes_nothing_to_the_terminal(
        self, fake_demucs, song, tmp_path, capfd
    ):
        """A host application's stdout/stderr are left alone, even though
        Demucs writes a progress bar."""
        result = process_track(
            str(song), str(tmp_path / "out"), enable_enhancement=True
        )

        assert result["success"] is True, result.get("error")
        captured = capfd.readouterr()
        assert captured.out == ""
        assert captured.err == ""

    def test_separation_output_reaches_callback(self, fake_demucs, song, tmp_path):
        chunks = []

        result = process_track(
            str(song), str(tmp_path / "out"), on_separation_output=chunks.append
        )

        assert result["success"] is True, result.get("error")
        assert "100%|" in "".join(chunks)


class TestPublicAPI:
    """What ``import music_stem_separator`` offers another program."""

    def test_all_names_resolve(self):
        for name in music_stem_separator.__all__:
            assert getattr(music_stem_separator, name) is not None

    def test_all_matches_lazy_exports(self):
        assert set(music_stem_separator.__all__) == {
            "__version__",
            *music_stem_separator._EXPORTS,
        }

    def test_unknown_name_raises_attribute_error(self):
        with pytest.raises(AttributeError):
            music_stem_separator.no_such_thing  # noqa: B018

    def test_import_is_lightweight(self):
        """Importing the package doesn't load the pipeline (spotdl, the audio
        stack) until a pipeline name is used."""
        code = (
            "import sys, music_stem_separator as m\n"
            "assert 'music_stem_separator.pipeline' not in sys.modules\n"
            "assert 'spotdl' not in sys.modules\n"
            "m.process_track\n"
            "assert 'music_stem_separator.pipeline' in sys.modules\n"
        )
        subprocess.run([sys.executable, "-c", code], check=True)

    def test_package_is_typed(self):
        marker = Path(music_stem_separator.__file__).parent / "py.typed"
        assert marker.exists()
