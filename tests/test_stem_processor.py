"""Tests for the stem processor module."""

import json

import numpy as np
import pytest
import soundfile as sf

from music_stem_separator.stem_processor import StemProcessor

SR = 44100


def _sine(freq: float, amplitude: float = 0.5, seconds: float = 1.0) -> np.ndarray:
    """Generate a mono sine wave."""
    t = np.arange(int(SR * seconds)) / SR
    return (amplitude * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _write_stereo(path, left: np.ndarray, right: np.ndarray) -> str:
    """Write a stereo float WAV and return its path as a string."""
    sf.write(str(path), np.stack([left, right], axis=1), SR, subtype="FLOAT")
    return str(path)


def _rms_gain_db(processed: np.ndarray, original: np.ndarray) -> float:
    """RMS level change in dB, ignoring the edges (fades / filter settling)."""
    edge = SR // 10
    num = np.sqrt(np.mean(processed[..., edge:-edge] ** 2))
    den = np.sqrt(np.mean(original[..., edge:-edge] ** 2))
    return float(20 * np.log10(num / den))


class TestStemProcessor:
    """Test cases for the StemProcessor class."""

    def test_stem_processor_initialization(self):
        """Test StemProcessor initialization."""
        processor = StemProcessor()
        assert processor.sample_rate == 44100
        assert processor.enable_enhancement is True

    def test_stem_processor_custom_initialization(self):
        """Test StemProcessor with custom settings."""
        processor = StemProcessor(sample_rate=48000, enable_enhancement=False)
        assert processor.sample_rate == 48000
        assert processor.enable_enhancement is False

    def test_load_audio_file_keeps_stereo(self, tmp_path):
        """Loading a stereo file keeps both channels (channels-first)."""
        processor = StemProcessor()
        path = _write_stereo(tmp_path / "in.wav", _sine(440), _sine(880))

        audio_data, sr = processor.load_audio_file(path)

        assert sr == SR
        assert audio_data.shape == (2, SR)

    def test_save_audio_file_stereo(self, tmp_path):
        """Channels-first stereo data is written as a 2-channel file."""
        processor = StemProcessor()
        audio_data = np.stack([_sine(440), _sine(880)])
        output_path = tmp_path / "out.wav"

        result = processor.save_audio_file(audio_data, output_path, SR)

        assert result["success"] is True
        assert result["duration_seconds"] == pytest.approx(1.0)
        info = sf.info(str(output_path))
        assert info.channels == 2
        assert info.frames == SR

    def test_normalize_audio(self):
        """Test audio normalization."""
        processor = StemProcessor()

        audio_data = np.array([2.0, -1.5, 0.5, -0.8, 1.2])
        normalized = processor.normalize_audio(audio_data)

        assert np.max(normalized) <= 1.0
        assert np.min(normalized) >= -1.0

    def test_normalize_audio_max_db(self):
        """Test audio normalization with max dB setting."""
        processor = StemProcessor()

        audio_data = np.random.rand(1000) * 2.0 - 1.0
        normalized = processor.normalize_audio(audio_data, max_db=-3.0)

        peak_db = 20 * np.log10(np.max(np.abs(normalized)))
        assert peak_db <= -2.9

    def test_apply_fade_in_out(self):
        """Test fade in/out application."""
        processor = StemProcessor()

        audio_data = np.ones(44100)
        faded = processor.apply_fade_in_out(audio_data, fade_duration=0.1)

        assert faded[0] < 1.0
        assert faded[-1] < 1.0
        assert np.max(faded) == pytest.approx(1.0, rel=1e-5)

    def test_apply_fade_in_out_stereo_fades_along_time(self):
        """Fades are applied along the time axis of every channel."""
        processor = StemProcessor()

        audio_data = np.ones((2, 44100))
        faded = processor.apply_fade_in_out(audio_data, fade_duration=0.1)

        assert faded.shape == (2, 44100)
        assert np.all(faded[:, 0] == 0.0)
        assert np.all(faded[:, -1] == 0.0)
        assert np.all(faded[:, 22050] == 1.0)

    def test_enhance_audio_quality_preserves_low_frequencies(self):
        """Brightening must not strip the low end (regression: -31 dB at 100 Hz)."""
        processor = StemProcessor()

        for freq in (100, 1000):
            tone = _sine(freq)
            enhanced = processor.enhance_audio_quality(tone)
            assert abs(_rms_gain_db(enhanced, tone)) < 0.5, f"{freq} Hz changed"

    def test_enhance_audio_quality_boosts_high_frequencies_gently(self):
        """Brightening is a gentle high-shelf boost, not a large one."""
        processor = StemProcessor()

        tone = _sine(14000)
        enhanced = processor.enhance_audio_quality(tone)

        assert 0.5 < _rms_gain_db(enhanced, tone) < 3.0

    def test_enhance_audio_quality_stereo_shape(self):
        """Enhancement keeps the channel layout."""
        processor = StemProcessor()

        audio_data = np.stack([_sine(440), _sine(880)])
        enhanced = processor.enhance_audio_quality(audio_data)

        assert enhanced.shape == audio_data.shape

    def test_enhance_audio_quality_disabled(self):
        """Test audio enhancement when disabled."""
        processor = StemProcessor(enable_enhancement=False)

        audio_data = np.random.rand(44100)
        enhanced = processor.enhance_audio_quality(audio_data)

        np.testing.assert_array_equal(enhanced, audio_data)

    def test_process_single_stem_preserves_stereo(self, tmp_path):
        """A stereo stem stays stereo (regression: stems were downmixed to mono)."""
        processor = StemProcessor()
        input_file = _write_stereo(tmp_path / "vocals.wav", _sine(440), _sine(880))
        output_file = tmp_path / "vocals_processed.wav"

        result = processor.process_single_stem(input_file, output_file, "vocals")

        assert result["success"] is True
        processed, _ = sf.read(str(output_file))
        assert processed.shape == (SR, 2)
        # Left and right must still be different signals.
        assert not np.allclose(processed[:, 0], processed[:, 1], atol=1e-3)

    def test_process_single_stem_does_not_boost_quiet_stem(self, tmp_path):
        """A quiet stem is not normalised up to full scale."""
        processor = StemProcessor(enable_enhancement=False)
        quiet = _sine(440, amplitude=0.1)
        input_file = _write_stereo(tmp_path / "bass.wav", quiet, quiet)
        output_file = tmp_path / "bass_processed.wav"

        result = processor.process_single_stem(input_file, output_file, "bass")

        assert result["success"] is True
        processed, _ = sf.read(str(output_file))
        assert np.max(np.abs(processed)) == pytest.approx(0.1, rel=0.01)

    def test_process_single_stem_skips_brightening_for_bass(self, tmp_path):
        """Low-frequency stems are not brightened."""
        processor = StemProcessor()
        tone = _sine(14000)
        input_file = _write_stereo(tmp_path / "bass.wav", tone, tone)

        result = processor.process_single_stem(
            input_file, tmp_path / "out.wav", stem_name="bass"
        )

        assert result["processing_applied"] is False

    def test_process_single_stem_missing_file(self, tmp_path):
        """A missing input file is reported, not raised."""
        processor = StemProcessor()

        result = processor.process_single_stem(
            tmp_path / "missing.wav", tmp_path / "out.wav"
        )

        assert result["success"] is False
        assert "error" in result

    def test_process_stem_files_preserves_relative_levels(self, tmp_path):
        """Stems keep their level relative to each other so they still sum to
        the mix (regression: each stem was peak-normalised independently)."""
        processor = StemProcessor(enable_enhancement=False)
        loud, quiet = _sine(440, 0.5), _sine(440, 0.1)
        stem_files = {
            "vocals": _write_stereo(tmp_path / "vocals.wav", loud, loud),
            "other": _write_stereo(tmp_path / "other.wav", quiet, quiet),
        }

        results = processor.process_stem_files(stem_files, tmp_path / "out")

        assert results["success"] is True
        assert set(results["processed_stems"]) == {"vocals", "other"}
        peaks = {}
        for name, stem in results["processed_stems"].items():
            data, _ = sf.read(stem["output_file"])
            assert data.shape[1] == 2
            peaks[name] = np.max(np.abs(data))
        assert peaks["vocals"] == pytest.approx(0.5, rel=0.01)
        assert peaks["other"] == pytest.approx(0.1, rel=0.01)

    def test_process_stem_files_applies_common_gain_when_clipping(self, tmp_path):
        """If any stem would clip, every stem is scaled by the same factor."""
        processor = StemProcessor(enable_enhancement=False)
        hot, quiet = _sine(440, 1.5), _sine(440, 0.3)
        stem_files = {
            "vocals": _write_stereo(tmp_path / "vocals.wav", hot, hot),
            "other": _write_stereo(tmp_path / "other.wav", quiet, quiet),
        }

        results = processor.process_stem_files(stem_files, tmp_path / "out")

        peaks = {}
        for name, stem in results["processed_stems"].items():
            data, _ = sf.read(stem["output_file"])
            peaks[name] = np.max(np.abs(data))
        assert peaks["vocals"] <= 1.0
        assert peaks["vocals"] / peaks["other"] == pytest.approx(5.0, rel=0.01)
        assert results["gain_applied"] < 1.0

    def test_process_stem_files_reports_failed_stem(self, tmp_path):
        """A stem that cannot be loaded is reported and fails the batch."""
        processor = StemProcessor()
        tone = _sine(440)
        stem_files = {
            "vocals": _write_stereo(tmp_path / "vocals.wav", tone, tone),
            "other": str(tmp_path / "missing.wav"),
        }

        results = processor.process_stem_files(stem_files, tmp_path / "out")

        assert results["success"] is False
        assert "other" in results["failed_stems"]
        assert "vocals" in results["processed_stems"]

    def test_process_stem_files_includes_settings(self, tmp_path):
        """The batch result records the settings used (for metadata)."""
        processor = StemProcessor()
        tone = _sine(440)
        stem_files = {"vocals": _write_stereo(tmp_path / "vocals.wav", tone, tone)}

        results = processor.process_stem_files(stem_files, tmp_path / "out")

        assert results["settings"] == processor.get_processing_settings()

    def test_get_processing_settings(self):
        """Test processing settings retrieval."""
        processor = StemProcessor()
        settings = processor.get_processing_settings()

        assert "sample_rate" in settings
        assert "enable_enhancement" in settings
        assert settings["sample_rate"] == 44100

    def test_validate_audio_data(self):
        """Test audio data validation."""
        processor = StemProcessor()

        assert processor.validate_audio_data(np.random.rand(1000)) is True
        assert processor.validate_audio_data(np.random.rand(2, 1000)) is True

        assert processor.validate_audio_data(None) is False
        assert processor.validate_audio_data([]) is False
        assert processor.validate_audio_data(np.array([])) is False
        assert processor.validate_audio_data(np.zeros((2, 0))) is False
        assert processor.validate_audio_data(np.array([0.0, np.nan])) is False

    def test_calculate_audio_metrics(self):
        """Test audio metrics calculation."""
        processor = StemProcessor()

        audio_data = np.random.rand(44100) * 0.5
        metrics = processor.calculate_audio_metrics(audio_data)

        assert "peak_amplitude" in metrics
        assert "rms_level" in metrics
        assert metrics["peak_amplitude"] <= 1.0
        assert metrics["duration_seconds"] == pytest.approx(1.0, rel=0.1)

    def test_calculate_audio_metrics_stereo_duration(self):
        """Duration is measured along time, not across channels."""
        processor = StemProcessor()

        metrics = processor.calculate_audio_metrics(np.stack([_sine(440)] * 2))

        assert metrics["duration_seconds"] == pytest.approx(1.0)
        assert metrics["channels"] == 2

    def test_calculate_audio_metrics_silence_is_valid_json(self):
        """A silent stem must not produce -Infinity (invalid JSON)."""
        processor = StemProcessor()

        metrics = processor.calculate_audio_metrics(np.zeros(44100, dtype=np.float32))

        assert metrics["peak_db"] is None
        json.loads(json.dumps(metrics, allow_nan=False))
