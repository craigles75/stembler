"""The stem separation pipeline, usable from the CLI or from another program.

Nothing here writes to stdout or stderr. Progress is reported through
optional callbacks and through the ``music_stem_separator`` loggers, so a
host application decides what (if anything) to show.
"""

import logging
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .input_processor import InputProcessor
from .output_manager import OutputManager
from .separator import StemSeparator
from .stem_processor import StemProcessor

logger = logging.getLogger(__name__)

# Pipeline stages, in the order they run (ProgressEvent.stage).
STAGE_INPUT = "input"
STAGE_SEPARATION = "separation"
STAGE_ENHANCEMENT = "enhancement"
STAGE_OUTPUT = "output"
STAGES = (STAGE_INPUT, STAGE_SEPARATION, STAGE_ENHANCEMENT, STAGE_OUTPUT)

# What happened within a stage (ProgressEvent.status).
STATUS_STARTED = "started"
STATUS_COMPLETED = "completed"
STATUS_WARNING = "warning"


@dataclass(frozen=True)
class ProgressEvent:
    """
    A step of progress through the pipeline.

    Attributes:
        stage: One of ``STAGES``
        status: ``STATUS_STARTED``, ``STATUS_COMPLETED`` or ``STATUS_WARNING``
            (the stage hit a non-fatal problem and the run continues)
        message: Human-readable description
    """

    stage: str
    status: str
    message: str


ProgressCallback = Callable[[ProgressEvent], None]
"""Called with a ``ProgressEvent`` as the pipeline advances."""

SeparationOutputCallback = Callable[[str], None]
"""Called with raw chunks of Demucs' progress output (tqdm text)."""


def process_track(
    input_path: str,
    output_dir: str,
    model_name: str = "htdemucs",
    device: Optional[str] = None,
    enable_enhancement: bool = False,
    timeout: int = StemSeparator.DEFAULT_TIMEOUT_SECONDS,
    on_progress: Optional[ProgressCallback] = None,
    on_separation_output: Optional[SeparationOutputCallback] = None,
) -> dict:
    """
    Process a single track through the complete stem separation pipeline.

    Runs input handling, Demucs separation, optional enhancement and output
    organisation, then removes its private working directory. Failures are
    reported in the result rather than raised.

    Args:
        input_path: Input file path, Spotify track link or audio URL
        output_dir: Output directory
        model_name: Demucs model name
        device: Device to use for processing (None to auto-detect)
        enable_enhancement: Whether to apply audio enhancement (off by
            default: stems are saved exactly as separated)
        timeout: Max seconds to allow the separation step to run
        on_progress: Optional callback receiving a ``ProgressEvent`` as each
            stage starts and finishes. An exception it raises ends the run
            as a failure.
        on_separation_output: Optional callback receiving Demucs' raw
            progress output as it is produced

    Returns:
        Processing result dictionary: ``success`` plus either ``error`` or
        the output details (``track_name``, ``stems_separated``,
        ``output_structure``, ``summary_report``, ``output_summary``, ...)
    """

    def report(stage: str, status: str, message: str) -> None:
        # INFO even for warnings: the event already carries the status, and
        # the CLI shows WARNING records too, which would print it twice.
        logger.info("[%s] %s", stage, message)
        if on_progress is not None:
            on_progress(ProgressEvent(stage, status, message))

    # Intermediate files (downloaded input, raw stems, enhanced stems) live in
    # a private, uniquely named directory that is removed in the finally block
    # below. It is deliberately not inside output_dir: deleting fixed names
    # there could destroy a user's own folder, and two runs would collide.
    work_dir = Path(tempfile.mkdtemp(prefix="stem_separator_"))
    input_dir = work_dir / "input"
    stems_dir = work_dir / "stems"
    processed_dir = work_dir / "processed"

    try:
        # Step 1: Process input
        report(STAGE_INPUT, STATUS_STARTED, "Processing input...")
        input_processor = InputProcessor()
        input_result = input_processor.process_input(
            input_path, temp_dir=str(input_dir)
        )

        if not input_result["success"]:
            return {
                "success": False,
                "error": f"Input processing failed: {input_result.get('error', 'Unknown error')}",
            }

        audio_file = input_result["audio_file"]
        input_type = input_result["input_type"]

        message = f"Input processed: {input_type}"
        if input_result.get("matched_title"):
            # Spotify audio comes from a provider search; show what matched so
            # a wrong recording (live version, cover) is not silent.
            message += (
                f"\n   Matched: {input_result['matched_title']} "
                f"({input_result.get('matched_source') or 'unknown source'})"
            )
        report(STAGE_INPUT, STATUS_COMPLETED, message)
        logger.info("Audio file: %s", audio_file)

        # Step 2: Separate stems
        separator = StemSeparator(
            model_name=model_name,
            device=device,
            timeout=timeout,
            output_callback=on_separation_output,
        )
        report(
            STAGE_SEPARATION,
            STATUS_STARTED,
            f"Separating stems using {model_name} on {separator.device}...",
        )
        separation_result = separator.separate_stems(audio_file, str(stems_dir))

        if not separation_result["success"]:
            return {
                "success": False,
                "error": f"Stem separation failed: {separation_result.get('error', 'Unknown error')}",
            }

        stems = separation_result.get("stems", {})
        report(STAGE_SEPARATION, STATUS_COMPLETED, "Stem separation completed")
        logger.info("Separated %d stems: %s", len(stems), list(stems.keys()))

        # Step 3: Process stems (enhancement)
        processing_results = None
        if enable_enhancement:
            report(STAGE_ENHANCEMENT, STATUS_STARTED, "Enhancing audio quality...")
            stem_processor = StemProcessor(enable_enhancement=True)
            processing_results = stem_processor.process_stem_files(
                separation_result["stems"], str(processed_dir)
            )

            if processing_results["success"]:
                report(
                    STAGE_ENHANCEMENT, STATUS_COMPLETED, "Audio enhancement completed"
                )
                # Update stem paths to processed versions
                for stem_name, result in processing_results["processed_stems"].items():
                    separation_result["stems"][stem_name] = result["output_file"]
            else:
                reasons = "; ".join(
                    f"{stem}: {failure.get('error', 'unknown error')}"
                    for stem, failure in processing_results.get(
                        "failed_stems", {}
                    ).items()
                )
                report(
                    STAGE_ENHANCEMENT,
                    STATUS_WARNING,
                    "Audio enhancement failed, using original stems"
                    + (f" ({reasons})" if reasons else ""),
                )

        # Step 4: Organize output
        report(STAGE_OUTPUT, STATUS_STARTED, "Organizing output files...")
        track_name = Path(audio_file).stem
        output_manager = OutputManager(output_dir)

        organization_result = output_manager.organize_stem_files(
            separation_result["stems"], track_name
        )

        if not organization_result["success"]:
            return {
                "success": False,
                "error": f"Output organization failed: {organization_result.get('error', 'Unknown error')}",
            }

        # Point downstream reporting at the final organized files rather than the
        # soon-to-be-deleted temp copies.
        if organization_result.get("organized_files"):
            separation_result["stems"] = organization_result["organized_files"]

        # Step 5: Generate metadata and reports
        metadata = output_manager.generate_metadata(
            track_name, separation_result, processing_results, source_info=input_result
        )

        output_structure = organization_result["output_structure"]
        metadata_result = output_manager.save_metadata(
            metadata, output_structure["track_dir"]
        )

        summary_report = output_manager.create_summary_report(
            track_name,
            separation_result,
            processing_results,
            output_structure,
            source_info=input_result,
        )

        output_summary = output_manager.get_output_summary(output_structure)

        return {
            "success": True,
            "track_name": track_name,
            "input_type": input_type,
            "stems_separated": list(separation_result["stems"].keys()),
            "enhancement_applied": bool(
                enable_enhancement
                and processing_results
                and processing_results["success"]
            ),
            "output_structure": output_structure,
            "metadata_saved": metadata_result["success"] if metadata_result else False,
            "summary_report": summary_report,
            "output_summary": output_summary,
        }

    except Exception as e:
        # The traceback goes to the log (shown by the CLI with --verbose);
        # the caller gets the message in the result.
        logger.error("Processing failed: %s", e, exc_info=True)
        return {"success": False, "error": str(e)}

    finally:
        # Always remove the working directory, regardless of success or failure.
        logger.debug("Removing working directory %s", work_dir)
        shutil.rmtree(work_dir, ignore_errors=True)
