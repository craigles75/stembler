"""Command-line interface for the music stem separator."""

import logging
import sys
import traceback
from typing import Optional

import click
from dotenv import load_dotenv

from . import __version__
from .pipeline import (
    STAGE_ENHANCEMENT,
    STAGE_INPUT,
    STAGE_OUTPUT,
    STAGE_SEPARATION,
    STATUS_STARTED,
    STATUS_WARNING,
    ProgressEvent,
    process_track,
)
from .separator import StemSeparator

_LOG_HANDLER_NAME = "stem-separator-console"

# How each pipeline stage's progress messages are decorated on the console.
_STAGE_ICONS = {
    STAGE_INPUT: "🔍",
    STAGE_SEPARATION: "🤖",
    STAGE_ENHANCEMENT: "🎛️ ",
    STAGE_OUTPUT: "📁",
}
_DONE_ICON = "✅"
_WARNING_ICON = "⚠️ "


def echo_progress(event: ProgressEvent) -> None:
    """
    Print a pipeline progress event to the console.

    Args:
        event: The event to show
    """
    if event.status == STATUS_WARNING:
        icon = _WARNING_ICON
    elif event.status == STATUS_STARTED:
        icon = _STAGE_ICONS.get(event.stage, "•")
    else:
        icon = _DONE_ICON
    click.echo(f"{icon} {event.message}")


def echo_separation_output(text: str) -> None:
    """
    Show Demucs' progress bar on stderr as it is produced.

    Args:
        text: A chunk of Demucs' raw progress output
    """
    sys.stderr.write(text)
    sys.stderr.flush()


def setup_logging(verbose: bool = False) -> None:
    """
    Set up console logging.

    Logs go to stderr so they never mix with the command's normal output.
    By default only warnings are shown: routine INFO chatter is hidden, and
    errors are left out because every failure is already reported once, by
    the CLI, from the pipeline's result. With ``verbose`` everything is shown.

    Args:
        verbose: Show all log records (DEBUG and up) with timestamps
    """
    root = logging.getLogger()
    for existing in list(root.handlers):
        if existing.get_name() == _LOG_HANDLER_NAME:
            root.removeHandler(existing)

    handler = logging.StreamHandler(sys.stderr)
    handler.set_name(_LOG_HANDLER_NAME)

    if verbose:
        root.setLevel(logging.DEBUG)
        handler.setFormatter(
            logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
        )
    else:
        root.setLevel(logging.WARNING)
        handler.setFormatter(logging.Formatter("⚠️  %(message)s"))
        handler.addFilter(lambda record: record.levelno < logging.ERROR)

    root.addHandler(handler)


@click.command()
@click.argument("input_path", type=str)
@click.option(
    "--output",
    "-o",
    default="./output",
    help="Output directory for separated stems (default: ./output)",
)
@click.option(
    "--model",
    "-m",
    type=click.Choice(StemSeparator.AVAILABLE_MODELS),
    default="htdemucs",
    show_default=True,
    help="Demucs model to use",
)
@click.option(
    "--device",
    "-d",
    type=click.Choice(StemSeparator.DEVICES),
    default=None,
    help="Device to run on (default: auto-detect, preferring cuda, then mps, then cpu)",
)
@click.option(
    "--enhance/--no-enhance",
    default=False,
    help="Brighten vocals and other stems with a gentle high-frequency boost "
    "(default: off, stems are saved exactly as separated)",
)
@click.option(
    "--timeout",
    type=click.IntRange(min=1),
    default=StemSeparator.DEFAULT_TIMEOUT_SECONDS,
    show_default=True,
    help="Max seconds to allow the separation step to run",
)
@click.option("--verbose", "-v", is_flag=True, help="Enable verbose output")
@click.version_option(version=__version__, prog_name="Music Stem Separator")
def main(
    input_path: str,
    output: str,
    model: str,
    device: Optional[str],
    enhance: bool,
    timeout: int,
    verbose: bool,
) -> None:
    """
    Music Stem Separator - AI-powered audio stem separation tool.

    Separates audio files or Spotify tracks into drums, bass, vocals, and other instruments.

    INPUT_PATH can be:
    - Path to a local audio file (MP3, WAV, FLAC, etc.)
    - Spotify track URL (https://open.spotify.com/track/...)
    - Spotify URI (spotify:track:...)
    - Direct URL to audio file (MP3, WAV, FLAC, etc.)

    Examples:
    \b
        stem-separator song.mp3
        stem-separator song.mp3 --model htdemucs_ft --output ./my_stems
        stem-separator "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"
        stem-separator "https://example.com/audio.mp3"
    """
    # Load Spotify (and any other) credentials from a local .env file if present.
    load_dotenv()

    setup_logging(verbose)

    click.echo("🎵 Music Stem Separator v{} 🎵".format(__version__))
    click.echo("=" * 50)

    try:
        result = process_track(
            input_path=input_path,
            output_dir=output,
            model_name=model,
            device=device,
            enable_enhancement=enhance,
            timeout=timeout,
            on_progress=echo_progress,
            on_separation_output=echo_separation_output,
        )

        if result["success"]:
            click.echo("\n✅ Stem separation completed successfully!")

            if "summary_report" in result:
                click.echo("\n" + result["summary_report"])

            if "output_summary" in result:
                summary = result["output_summary"]
                click.echo(f"\n📁 Output Location: {summary['track_directory']}")
                click.echo(f"📊 Total Files: {summary['total_files']}")
                click.echo(f"💾 Total Size: {summary.get('total_size_mb', 0):.1f} MB")

        else:
            click.echo(f"\n❌ Error: {result.get('error', 'Unknown error')}")
            sys.exit(1)

    except KeyboardInterrupt:
        click.echo("\n\n⏹️  Operation cancelled by user")
        sys.exit(1)
    except Exception as e:
        click.echo(f"\n💥 Unexpected error: {e}")
        if verbose:
            click.echo(traceback.format_exc(), err=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
