"""Tests for the output manager module."""

import tempfile
import json
from pathlib import Path

from music_stem_separator.output_manager import OutputManager


class TestOutputManager:
    """Test cases for the OutputManager class."""

    def test_output_manager_initialization(self):
        """Test OutputManager initialization."""
        manager = OutputManager("/tmp/output")
        assert manager.base_output_dir == Path("/tmp/output")
        assert manager.create_subdirs is True

    def test_output_manager_custom_initialization(self):
        """Test OutputManager with custom settings."""
        manager = OutputManager(
            "/tmp/custom", create_subdirs=False, organize_by_date=True
        )
        assert manager.base_output_dir == Path("/tmp/custom")
        assert manager.create_subdirs is False
        assert manager.organize_by_date is True

    def test_create_output_structure_default(self):
        """Test default output directory structure creation."""
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = OutputManager(temp_dir)
            track_name = "test_song"

            structure = manager.create_output_structure(track_name)

            assert structure["success"] is True
            assert structure["track_dir"].exists()
            assert structure["stems_dir"].exists()
            assert "test_song" in str(structure["track_dir"])

    def test_create_output_structure_no_subdirs(self):
        """Test output structure without subdirectories."""
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = OutputManager(temp_dir, create_subdirs=False)
            track_name = "test_song"

            structure = manager.create_output_structure(track_name)

            assert structure["success"] is True
            assert structure["track_dir"] == manager.base_output_dir

    def test_organize_stem_files(self):
        """Test stem file organization."""
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = OutputManager(temp_dir)

            # Create test stem files
            stem_files = {}
            for stem in ["drums", "bass", "vocals", "other"]:
                test_file = Path(temp_dir) / f"{stem}.wav"
                test_file.touch()
                stem_files[stem] = str(test_file)

            track_name = "test_song"
            result = manager.organize_stem_files(stem_files, track_name)

            assert result["success"] is True
            assert len(result["organized_files"]) == 4

    def test_generate_metadata(self):
        """Test metadata generation."""
        manager = OutputManager("/tmp/output")

        separation_result = {
            "audio_file": "/tmp/input.mp3",
            "model_used": "htdemucs",
            "device_used": "cpu",
        }

        processing_results = {
            "processed_stems": {
                "drums": {"metrics": {"peak_amplitude": 0.8}},
                "vocals": {"metrics": {"peak_amplitude": 0.9}},
            }
        }

        metadata = manager.generate_metadata(
            "test_song", separation_result, processing_results
        )

        assert metadata["track_name"] == "test_song"
        assert metadata["source"] == "/tmp/input.mp3"
        assert metadata["model_used"] == "htdemucs"
        assert "timestamp" in metadata
        assert "stems" in metadata

    def test_save_metadata(self):
        """Test metadata saving."""
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = OutputManager(temp_dir)

            metadata = {"track_name": "test_song", "timestamp": "2023-01-01T00:00:00"}

            output_dir = Path(temp_dir) / "test_song"
            result = manager.save_metadata(metadata, output_dir)

            assert result["success"] is True
            metadata_file = output_dir / "metadata.json"
            assert metadata_file.exists()

            # Verify content
            with open(metadata_file) as f:
                saved_metadata = json.load(f)
            assert saved_metadata["track_name"] == "test_song"

    def test_create_summary_report(self):
        """Test summary report creation."""
        manager = OutputManager("/tmp/output")

        separation_result = {
            "success": True,
            "model_used": "htdemucs",
            "stems": {"drums": "/tmp/drums.wav"},
        }

        processing_results = {
            "success": True,
            "processed_stems": {"drums": {"metrics": {"duration_seconds": 180}}},
        }

        output_paths = {
            "track_dir": Path("/tmp/output/test_song"),
            "stems_dir": Path("/tmp/output/test_song/stems"),
        }

        report = manager.create_summary_report(
            "test_song", separation_result, processing_results, output_paths
        )

        assert "Track Name" in report
        assert "test_song" in report
        assert "Model Used" in report
        assert "htdemucs" in report

    def test_cleanup_temp_files(self):
        """Test temporary file cleanup."""
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = OutputManager(temp_dir)

            # Create test files
            temp_files = []
            for i in range(3):
                test_file = Path(temp_dir) / f"temp_{i}.wav"
                test_file.touch()
                temp_files.append(str(test_file))

            # Verify files exist
            for file_path in temp_files:
                assert Path(file_path).exists()

            # Clean up
            manager.cleanup_temp_files(temp_files)

            # Verify files are removed
            for file_path in temp_files:
                assert not Path(file_path).exists()

    def test_get_output_summary(self):
        """Test output summary generation."""
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = OutputManager(temp_dir)

            # Create test output structure
            track_dir = Path(temp_dir) / "test_song"
            stems_dir = track_dir / "stems"
            stems_dir.mkdir(parents=True)

            # Create test stem files
            for stem in ["drums", "bass", "vocals", "other"]:
                (stems_dir / f"{stem}.wav").touch()

            output_paths = {"track_dir": track_dir, "stems_dir": stems_dir}

            summary = manager.get_output_summary(output_paths)

            assert summary["track_directory"] == str(track_dir)
            assert summary["stems_directory"] == str(stems_dir)
            assert len(summary["stem_files"]) == 4

    def test_validate_output_files(self):
        """Test output file validation."""
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = OutputManager(temp_dir)

            # Create test files
            stem_files = []
            for stem in ["drums", "bass", "vocals", "other"]:
                test_file = Path(temp_dir) / f"{stem}.wav"
                test_file.touch()
                stem_files.append(str(test_file))

            validation = manager.validate_output_files(stem_files)

            assert validation["all_exist"] is True
            assert len(validation["existing_files"]) == 4
            assert len(validation["missing_files"]) == 0

    def test_validate_output_files_missing(self):
        """Test output file validation with missing files."""
        manager = OutputManager("/tmp/output")

        stem_files = ["/tmp/nonexistent1.wav", "/tmp/nonexistent2.wav"]
        validation = manager.validate_output_files(stem_files)

        assert validation["all_exist"] is False
        assert len(validation["existing_files"]) == 0
        assert len(validation["missing_files"]) == 2

    def test_get_file_size_info(self):
        """Test file size information gathering."""
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = OutputManager(temp_dir)

            # Create test file with known content
            test_file = Path(temp_dir) / "test.wav"
            test_content = b"test audio data" * 1000
            test_file.write_bytes(test_content)

            size_info = manager.get_file_size_info([str(test_file)])

            assert size_info["total_size_bytes"] == len(test_content)
            assert size_info["total_size_mb"] > 0
            assert len(size_info["file_sizes"]) == 1


class TestOrganizeStemFiles:
    """Copying stems into the output structure."""

    def _stems(self, directory, names):
        stem_files = {}
        for name in names:
            path = Path(directory) / f"{name}.wav"
            path.write_bytes(b"RIFF" + name.encode())
            stem_files[name] = str(path)
        return stem_files

    def test_organize_fails_when_no_stems_copied(self, tmp_path):
        """Regression: success was reported with zero stems organised."""
        manager = OutputManager(tmp_path / "out")

        result = manager.organize_stem_files(
            {"drums": str(tmp_path / "missing.wav")}, "song"
        )

        assert result["success"] is False
        assert "drums" in result["error"]

    def test_organize_fails_when_some_stems_missing(self, tmp_path):
        """An incomplete set of stems is a failure, not a silent partial."""
        manager = OutputManager(tmp_path / "out")
        stem_files = self._stems(tmp_path, ["drums"])
        stem_files["vocals"] = str(tmp_path / "missing.wav")

        result = manager.organize_stem_files(stem_files, "song")

        assert result["success"] is False
        assert "vocals" in result["error"]
        assert "drums" not in result["error"]

    def test_organize_removes_stale_stems_from_previous_run(self, tmp_path):
        """Re-running with a model that makes fewer stems must not leave the
        old run's extra stems (e.g. guitar/piano from htdemucs_6s) behind."""
        manager = OutputManager(tmp_path / "out")
        src = tmp_path / "src"
        src.mkdir()

        first = manager.organize_stem_files(
            self._stems(src, ["drums", "vocals", "guitar", "piano"]), "song"
        )
        assert first["success"] is True
        stems_dir = first["output_structure"]["stems_dir"]
        unrelated = stems_dir / "my_own_notes.wav"
        unrelated.write_bytes(b"keep me")

        second = manager.organize_stem_files(
            self._stems(src, ["drums", "vocals"]), "song"
        )

        assert second["success"] is True
        names = sorted(p.name for p in stems_dir.glob("*.wav"))
        assert names == ["my_own_notes.wav", "song_drums.wav", "song_vocals.wav"]

    def test_organize_returns_final_paths(self, tmp_path):
        manager = OutputManager(tmp_path / "out")

        result = manager.organize_stem_files(self._stems(tmp_path, ["bass"]), "song")

        target = result["organized_files"]["bass"]
        assert target.name == "song_bass.wav"
        assert target.read_bytes() == b"RIFFbass"


class TestMetadata:
    """Metadata content."""

    SEPARATION = {
        "audio_file": "/var/tmp/stembler_x/input/Artist - Title.mp3",
        "model_used": "htdemucs",
        "device_used": "mps",
        "success": True,
        "stems": {"vocals": "/out/song/stems/song_vocals.wav"},
    }

    def test_metadata_records_original_source_not_temp_file(self):
        """Regression: source_file pointed at a deleted temp download."""
        manager = OutputManager("/tmp/output")
        source_info = {
            "input_type": "spotify_url",
            "source": "https://open.spotify.com/track/abc",
            "track_id": "abc",
            "matched_title": "Artist - Title",
            "matched_source": "https://yt.example/x",
        }

        metadata = manager.generate_metadata(
            "song", self.SEPARATION, source_info=source_info
        )

        assert metadata["source"] == "https://open.spotify.com/track/abc"
        assert metadata["input_type"] == "spotify_url"
        assert metadata["spotify_track_id"] == "abc"
        assert metadata["matched_title"] == "Artist - Title"
        assert metadata["matched_source"] == "https://yt.example/x"
        assert "stembler_x" not in json.dumps(metadata)

    def test_metadata_without_source_info_uses_audio_file(self):
        """Callers that pass no source info still get a source."""
        manager = OutputManager("/tmp/output")

        metadata = manager.generate_metadata("song", self.SEPARATION)

        assert metadata["source"] == self.SEPARATION["audio_file"]

    def test_metadata_includes_processing_settings(self):
        """Regression: processing_settings was always {}."""
        manager = OutputManager("/tmp/output")
        processing_results = {
            "success": True,
            "gain_applied": 0.8,
            "settings": {"sample_rate": 44100, "enable_enhancement": True},
            "processed_stems": {"vocals": {"metrics": {"peak_db": -0.1}}},
        }

        metadata = manager.generate_metadata(
            "song", self.SEPARATION, processing_results
        )

        assert metadata["processing_applied"] is True
        assert metadata["processing_settings"]["sample_rate"] == 44100
        assert metadata["processing_gain"] == 0.8
        assert metadata["stems"]["vocals"]["metrics"] == {"peak_db": -0.1}

    def test_metadata_without_processing_says_not_applied(self):
        manager = OutputManager("/tmp/output")

        metadata = manager.generate_metadata("song", self.SEPARATION)

        assert metadata["processing_applied"] is False

    def test_save_metadata_writes_strict_json(self, tmp_path):
        """Non-finite numbers must not be written as bare Infinity/NaN."""
        manager = OutputManager(tmp_path)

        result = manager.save_metadata(
            {"peak_db": float("-inf"), "ok": 1.5, "nested": [float("nan")]}, tmp_path
        )

        assert result["success"] is True
        text = (tmp_path / "metadata.json").read_text()
        assert "Infinity" not in text and "NaN" not in text
        assert json.loads(text) == {"peak_db": None, "ok": 1.5, "nested": [None]}

    def test_summary_report_handles_silent_stem(self):
        """A stem with no peak level (silence) renders as N/A."""
        manager = OutputManager("/tmp/output")
        processing_results = {
            "success": True,
            "processed_stems": {
                "vocals": {"metrics": {"duration_seconds": 3.0, "peak_db": None}}
            },
        }

        report = manager.create_summary_report(
            "song", self.SEPARATION, processing_results, {}
        )

        assert "Peak: N/A" in report

    def test_summary_report_shows_source(self):
        manager = OutputManager("/tmp/output")

        report = manager.create_summary_report(
            "song",
            self.SEPARATION,
            None,
            {},
            source_info={"source": "https://example.com/a.mp3"},
        )

        assert "https://example.com/a.mp3" in report
        assert "stembler_x" not in report
