"""End-to-end test with the real Demucs model.

Excluded from the default run because it is slow and needs the model weights
(downloaded on first use). Run it with::

    uv run pytest -m integration
"""

import json

import numpy as np
import pytest
import soundfile as sf

from music_stem_separator.cli import process_track

pytestmark = pytest.mark.integration

SR = 44100


@pytest.fixture(scope="module")
def stereo_clip(tmp_path_factory):
    """Four seconds of stereo audio with different content in each channel."""
    t = np.arange(SR * 4) / SR
    left = 0.3 * np.sin(2 * np.pi * 110 * t) + 0.1 * np.sin(2 * np.pi * 880 * t)
    right = 0.3 * np.sin(2 * np.pi * 165 * t) + 0.1 * np.sin(2 * np.pi * 1320 * t)
    path = tmp_path_factory.mktemp("clip") / "clip.wav"
    sf.write(str(path), np.stack([left, right], axis=1), SR)
    return path


@pytest.mark.parametrize("enhance", [False, True])
def test_real_separation_produces_stereo_stems(stereo_clip, tmp_path, enhance):
    """The real model's stems come out stereo, full length and sum to the mix."""
    output_dir = tmp_path / "out"

    result = process_track(
        str(stereo_clip), str(output_dir), enable_enhancement=enhance
    )

    assert result["success"] is True, result.get("error")
    assert sorted(result["stems_separated"]) == ["bass", "drums", "other", "vocals"]

    mix, _ = sf.read(str(stereo_clip))
    total = np.zeros_like(mix)
    for stem in result["stems_separated"]:
        data, sr = sf.read(str(output_dir / "clip" / "stems" / f"clip_{stem}.wav"))
        assert sr == SR
        assert data.shape == mix.shape, f"{stem} is not full-length stereo"
        total += data

    # Stems must still add up to (approximately) the original mix. Ignore the
    # edges, where enhancement applies short fades.
    edge = SR // 5
    residual = np.sqrt(np.mean((total - mix)[edge:-edge] ** 2))
    mix_rms = np.sqrt(np.mean(mix[edge:-edge] ** 2))
    assert residual < 0.2 * mix_rms

    metadata = json.loads((output_dir / "clip" / "metadata.json").read_text())
    assert metadata["source"] == str(stereo_clip)
    assert metadata["processing_applied"] is enhance
