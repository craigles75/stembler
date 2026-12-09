"""Shared fixtures for the pipeline and CLI tests."""

import sys
from unittest.mock import Mock, patch

import numpy as np
import pytest
import soundfile as sf

from music_stem_separator.separator import StemSeparator

PIPELINE_PATCHES = (
    "music_stem_separator.pipeline.OutputManager",
    "music_stem_separator.pipeline.StemProcessor",
    "music_stem_separator.pipeline.StemSeparator",
    "music_stem_separator.pipeline.InputProcessor",
)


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


@pytest.fixture
def pipeline():
    """Patch the four pipeline stages with mocks that succeed."""
    patchers = [patch(target) for target in PIPELINE_PATCHES]
    output_manager, stem_processor, separator, input_processor = [
        patcher.start() for patcher in patchers
    ]
    separator.return_value.device = "cpu"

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


# A stand-in for Demucs: writes real stereo WAV stems where Demucs would, and
# a tqdm-style progress line on stderr. argv: output_dir, model_name, track_name
FAKE_DEMUCS = """
import sys, pathlib
import numpy as np, soundfile as sf
sys.stderr.write('100%|##########| 5/5\\n')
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
