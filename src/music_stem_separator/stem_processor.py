"""Audio processing and enhancement for separated stems."""

import logging
import numpy as np
from pathlib import Path
from typing import Dict, Optional, Tuple, Union

try:
    import librosa
    import soundfile as sf
    from scipy import signal
except ImportError as e:
    raise ImportError(f"Required audio processing dependencies not installed: {e}")


from .constants import SUPPORTED_AUDIO_FORMATS

logger = logging.getLogger(__name__)


class StemProcessor:
    """Processor for enhancing and manipulating separated audio stems."""

    # Audio formats handled by the loader (librosa/soundfile), kept consistent
    # with the rest of the pipeline's supported inputs.
    SUPPORTED_FORMATS = list(SUPPORTED_AUDIO_FORMATS)

    # The brightening enhancement (a gentle high-shelf boost) adds nothing
    # useful to low-frequency stems, so it is skipped for these.
    LOW_FREQUENCY_STEMS = {"bass", "drums"}

    # High-shelf brightening: content above the corner is lifted by
    # 20*log10(1 + HIGH_SHELF_MIX) dB (~1.5 dB); content below is untouched.
    HIGH_SHELF_CORNER_HZ = 8000
    HIGH_SHELF_MIX = 0.19

    # Peak ceiling applied to processed stems. Stems are only ever turned
    # down to meet it (never boosted), and all stems of a track share one
    # gain so they still sum to the original mix.
    PEAK_CEILING_DB = -0.1

    def __init__(self, sample_rate: int = 44100, enable_enhancement: bool = True):
        """
        Initialize the stem processor.

        Args:
            sample_rate: Target sample rate for processing
            enable_enhancement: Whether to apply audio enhancement
        """
        self.sample_rate = sample_rate
        self.enable_enhancement = enable_enhancement

        logger.info(
            f"Initialized StemProcessor with sample_rate: {sample_rate}, enhancement: {enable_enhancement}"
        )

    def load_audio_file(self, file_path: Union[str, Path]) -> Tuple[np.ndarray, int]:
        """
        Load audio file and return audio data and sample rate.

        Channels are preserved: mono files load as shape (samples,), multi-channel
        files as (channels, samples). Time is always the last axis.

        Args:
            file_path: Path to audio file

        Returns:
            Tuple of (audio_data, sample_rate)
        """
        try:
            if not Path(file_path).is_file():
                raise FileNotFoundError(f"Audio file not found: {file_path}")

            audio_data, sr = librosa.load(
                str(file_path), sr=self.sample_rate, mono=False
            )
            logger.debug(
                f"Loaded audio file: {file_path}, "
                f"duration: {audio_data.shape[-1]/sr:.2f}s"
            )
            return audio_data, sr

        except Exception as e:
            logger.error(f"Failed to load audio file {file_path}: {e}")
            raise

    def save_audio_file(
        self, audio_data: np.ndarray, output_path: Union[str, Path], sample_rate: int
    ) -> Dict:
        """
        Save audio data to file.

        Args:
            audio_data: Audio data, shape (samples,) or (channels, samples)
            output_path: Output file path
            sample_rate: Sample rate for the audio

        Returns:
            Save operation result
        """
        try:
            output_path = Path(output_path)
            output_path.parent.mkdir(parents=True, exist_ok=True)

            # Ensure audio data is in valid range
            if not self.validate_audio_data(audio_data):
                raise ValueError("Invalid audio data")

            # Save as 32-bit float WAV for best quality. soundfile expects
            # (samples, channels), so transpose our channels-first layout.
            sf.write(str(output_path), audio_data.T, sample_rate, subtype="FLOAT")

            logger.debug(f"Saved audio file: {output_path}")
            return {
                "success": True,
                "file_path": str(output_path),
                "duration_seconds": audio_data.shape[-1] / sample_rate,
                "sample_rate": sample_rate,
            }

        except Exception as e:
            logger.error(f"Failed to save audio file {output_path}: {e}")
            return {"success": False, "error": str(e)}

    def normalize_audio(
        self, audio_data: np.ndarray, max_db: float = -0.1
    ) -> np.ndarray:
        """
        Normalize audio to prevent clipping and achieve target peak level.

        Args:
            audio_data: Input audio data
            max_db: Target peak level in dB

        Returns:
            Normalized audio data
        """
        if audio_data.size == 0:
            return audio_data

        # Find peak amplitude
        peak = np.max(np.abs(audio_data))

        if peak == 0:
            return audio_data

        # Calculate target amplitude from dB
        target_amplitude = 10 ** (max_db / 20.0)

        # Normalize to target level
        normalized = audio_data * (target_amplitude / peak)

        logger.debug(
            f"Normalized audio: peak {peak:.4f} -> {np.max(np.abs(normalized)):.4f}"
        )
        return normalized

    def apply_fade_in_out(
        self, audio_data: np.ndarray, fade_duration: float = 0.05
    ) -> np.ndarray:
        """
        Apply fade in and fade out to prevent clicks.

        Args:
            audio_data: Input audio data
            fade_duration: Fade duration in seconds

        Returns:
            Audio data with fades applied
        """
        if audio_data.size == 0:
            return audio_data

        fade_samples = int(fade_duration * self.sample_rate)
        fade_samples = min(
            fade_samples, audio_data.shape[-1] // 4
        )  # Max 25% of total length

        if fade_samples <= 0:
            return audio_data

        # Create fade curves
        fade_in = np.linspace(0, 1, fade_samples, dtype=audio_data.dtype)
        fade_out = np.linspace(1, 0, fade_samples, dtype=audio_data.dtype)

        # Apply fades along the time (last) axis so every channel is faded
        faded_audio = audio_data.copy()
        faded_audio[..., :fade_samples] *= fade_in
        faded_audio[..., -fade_samples:] *= fade_out

        return faded_audio

    def enhance_audio_quality(self, audio_data: np.ndarray) -> np.ndarray:
        """
        Brighten audio with a gentle high-shelf boost.

        Frequencies well below HIGH_SHELF_CORNER_HZ pass through unchanged;
        frequencies above it are lifted by roughly 1.5 dB.

        Args:
            audio_data: Input audio data

        Returns:
            Enhanced audio data
        """
        if not self.enable_enhancement or audio_data.size == 0:
            return audio_data

        try:
            # A high shelf built as "original + a little of its own top end".
            # Zero-phase filtering keeps the added highs time-aligned with the
            # original so the two sum cleanly instead of partially cancelling.
            sos = signal.butter(
                2,
                self.HIGH_SHELF_CORNER_HZ,
                btype="highpass",
                fs=self.sample_rate,
                output="sos",
            )
            high_freq = signal.sosfiltfilt(sos, audio_data, axis=-1)
            enhanced = audio_data + self.HIGH_SHELF_MIX * high_freq

            logger.debug("Applied audio enhancement")
            return enhanced.astype(audio_data.dtype, copy=False)

        except Exception as e:
            logger.warning(f"Audio enhancement failed, returning original: {e}")
            return audio_data

    def _peak_limit_gain(self, peak: float) -> float:
        """
        Gain that brings ``peak`` down to the peak ceiling.

        Args:
            peak: Peak absolute amplitude

        Returns:
            A gain <= 1.0 (audio is never boosted)
        """
        ceiling = 10 ** (self.PEAK_CEILING_DB / 20.0)
        if peak <= ceiling:
            return 1.0
        return ceiling / peak

    def _prepare_stem(
        self, input_file: Union[str, Path], stem_name: Optional[str]
    ) -> Tuple[np.ndarray, int, bool]:
        """
        Load a stem and apply enhancement and fades (no gain change yet).

        Args:
            input_file: Input stem file path
            stem_name: Name of the stem (bass/drums are not brightened)

        Returns:
            Tuple of (audio_data, sample_rate, enhancement_applied)
        """
        audio_data, sr = self.load_audio_file(input_file)

        if not self.validate_audio_data(audio_data):
            raise ValueError("Invalid audio data loaded")

        # Apply brightening only to stems where it helps; bass/drums are
        # left unenhanced.
        enhance = self.enable_enhancement and (
            stem_name is None or stem_name not in self.LOW_FREQUENCY_STEMS
        )
        if enhance:
            audio_data = self.enhance_audio_quality(audio_data)

        audio_data = self.apply_fade_in_out(audio_data)

        return audio_data, sr, enhance

    def _finish_stem(
        self,
        audio_data: np.ndarray,
        sample_rate: int,
        gain: float,
        enhanced: bool,
        input_file: Union[str, Path],
        output_file: Union[str, Path],
    ) -> Dict:
        """Apply the final gain to a prepared stem and save it."""
        if gain != 1.0:
            audio_data = audio_data * gain

        save_result = self.save_audio_file(audio_data, output_file, sample_rate)
        if not save_result["success"]:
            return {**save_result, "input_file": str(input_file)}

        return {
            "success": True,
            "input_file": str(input_file),
            "output_file": str(output_file),
            "processing_applied": enhanced,
            "gain_applied": gain,
            "metrics": self.calculate_audio_metrics(audio_data),
        }

    def process_single_stem(
        self,
        input_file: Union[str, Path],
        output_file: Union[str, Path],
        stem_name: Optional[str] = None,
    ) -> Dict:
        """
        Process a single stem file with enhancement.

        The stem keeps its original level; it is only turned down if it would
        otherwise exceed the peak ceiling.

        Args:
            input_file: Input stem file path
            output_file: Output processed file path
            stem_name: Name of the stem (used to skip brightening on
                low-frequency stems such as bass/drums)

        Returns:
            Processing result dictionary
        """
        try:
            audio_data, sr, enhanced = self._prepare_stem(input_file, stem_name)
            gain = self._peak_limit_gain(float(np.max(np.abs(audio_data))))
            return self._finish_stem(
                audio_data, sr, gain, enhanced, input_file, output_file
            )

        except Exception as e:
            logger.error(f"Failed to process stem {input_file}: {e}")
            return {"success": False, "input_file": str(input_file), "error": str(e)}

    def process_stem_files(
        self, stem_files: Dict[str, Union[str, Path]], output_dir: Union[str, Path]
    ) -> Dict:
        """
        Process multiple stem files.

        All stems of a track share a single gain, so their relative levels are
        preserved and they still sum to the original mix. The gain is 1.0
        unless a stem would exceed the peak ceiling.

        Args:
            stem_files: Dictionary mapping stem names to file paths
            output_dir: Output directory for processed files

        Returns:
            Processing results for all stems
        """
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        results = {
            "success": True,
            "processed_stems": {},
            "failed_stems": {},
            "gain_applied": 1.0,
            "settings": self.get_processing_settings(),
        }

        def record_failure(stem_name: str, failure: Dict) -> None:
            results["failed_stems"][stem_name] = failure
            results["success"] = False

        # Pass 1: load, enhance and fade every stem, keeping them in memory so
        # one common gain can be chosen from the loudest peak.
        prepared = {}
        for stem_name, input_file in stem_files.items():
            try:
                prepared[stem_name] = self._prepare_stem(input_file, stem_name)
            except Exception as e:
                logger.error(f"Failed to process stem {stem_name}: {e}")
                record_failure(
                    stem_name, {"input_file": str(input_file), "error": str(e)}
                )

        if prepared:
            loudest_peak = max(
                float(np.max(np.abs(audio))) for audio, _, _ in prepared.values()
            )
            results["gain_applied"] = self._peak_limit_gain(loudest_peak)

        # Pass 2: apply the common gain and save.
        for stem_name, (audio_data, sr, enhanced) in prepared.items():
            input_file = stem_files[stem_name]
            output_file = output_dir / f"{stem_name}_processed.wav"
            try:
                result = self._finish_stem(
                    audio_data,
                    sr,
                    results["gain_applied"],
                    enhanced,
                    input_file,
                    output_file,
                )
            except Exception as e:
                logger.error(f"Failed to process stem {stem_name}: {e}")
                result = {"success": False, "error": str(e)}

            if result["success"]:
                results["processed_stems"][stem_name] = result
            else:
                record_failure(stem_name, result)

        logger.info(
            f"Processed {len(results['processed_stems'])}/{len(stem_files)} stems successfully"
        )
        return results

    def validate_audio_data(self, audio_data) -> bool:
        """
        Validate audio data array.

        Args:
            audio_data: Audio data to validate

        Returns:
            True if valid, False otherwise
        """
        if audio_data is None:
            return False

        if not isinstance(audio_data, np.ndarray):
            return False

        if audio_data.size == 0:
            return False

        if not np.isfinite(audio_data).all():
            return False

        return True

    def calculate_audio_metrics(self, audio_data: np.ndarray) -> Dict:
        """
        Calculate metrics for audio data.

        Args:
            audio_data: Audio data, shape (samples,) or (channels, samples)

        Returns:
            Dictionary of audio metrics (JSON-serialisable)
        """
        if not self.validate_audio_data(audio_data):
            return {"error": "Invalid audio data"}

        try:
            # Spectral measures are taken on a mono mixdown; level measures
            # use every channel.
            mono = librosa.to_mono(audio_data) if audio_data.ndim > 1 else audio_data

            metrics = {
                "peak_amplitude": float(np.max(np.abs(audio_data))),
                "rms_level": float(np.sqrt(np.mean(audio_data**2))),
                "duration_seconds": audio_data.shape[-1] / self.sample_rate,
                "channels": 1 if audio_data.ndim == 1 else int(audio_data.shape[0]),
                "zero_crossings": int(librosa.zero_crossings(mono).sum()),
                "spectral_centroid": float(
                    np.mean(
                        librosa.feature.spectral_centroid(y=mono, sr=self.sample_rate)
                    )
                ),
            }

            # Peak level in dB. A silent stem has no finite dB value; use None
            # rather than -inf, which is not valid JSON.
            if metrics["peak_amplitude"] > 0:
                metrics["peak_db"] = float(20 * np.log10(metrics["peak_amplitude"]))
            else:
                metrics["peak_db"] = None

            return metrics

        except Exception as e:
            logger.warning(f"Failed to calculate audio metrics: {e}")
            return {"error": str(e)}

    def get_processing_settings(self) -> Dict:
        """
        Get current processing settings.

        Returns:
            Dictionary of current settings
        """
        return {
            "sample_rate": self.sample_rate,
            "enable_enhancement": self.enable_enhancement,
            "supported_formats": list(self.SUPPORTED_FORMATS),
        }
