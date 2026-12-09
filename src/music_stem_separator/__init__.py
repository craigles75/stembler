"""Music Stem Separator - AI-powered audio stem separation tool.

Use it from another program through this package's public API::

    from music_stem_separator import process_track

    result = process_track("song.mp3", "./output")
    if result["success"]:
        print(result["output_structure"]["stems_dir"])

The library never prints: pass ``on_progress`` (and optionally
``on_separation_output``) to ``process_track`` to follow a run, or configure
the ``music_stem_separator`` logger. Spotify downloads read
``SPOTIFY_CLIENT_ID`` / ``SPOTIFY_CLIENT_SECRET`` from the environment; unlike
the CLI, the library does not load a ``.env`` file.

Exports are loaded on first use, so ``import music_stem_separator`` stays
cheap (the pipeline pulls in spotdl and the audio stack).
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

__version__ = "0.1.0"

# Public name -> module that defines it.
_EXPORTS = {
    "process_track": "pipeline",
    "ProgressEvent": "pipeline",
    "ProgressCallback": "pipeline",
    "SeparationOutputCallback": "pipeline",
    "STAGES": "pipeline",
    "STAGE_INPUT": "pipeline",
    "STAGE_SEPARATION": "pipeline",
    "STAGE_ENHANCEMENT": "pipeline",
    "STAGE_OUTPUT": "pipeline",
    "STATUS_STARTED": "pipeline",
    "STATUS_COMPLETED": "pipeline",
    "STATUS_WARNING": "pipeline",
    "StemSeparator": "separator",
    "SUPPORTED_AUDIO_FORMATS": "constants",
}

# Spelled out (not derived from _EXPORTS) so linters and type checkers see it;
# tests check the two agree.
__all__ = [
    "__version__",
    "process_track",
    "ProgressEvent",
    "ProgressCallback",
    "SeparationOutputCallback",
    "STAGES",
    "STAGE_INPUT",
    "STAGE_SEPARATION",
    "STAGE_ENHANCEMENT",
    "STAGE_OUTPUT",
    "STATUS_STARTED",
    "STATUS_COMPLETED",
    "STATUS_WARNING",
    "StemSeparator",
    "SUPPORTED_AUDIO_FORMATS",
]

if TYPE_CHECKING:
    from .constants import SUPPORTED_AUDIO_FORMATS
    from .pipeline import (
        STAGE_ENHANCEMENT,
        STAGE_INPUT,
        STAGE_OUTPUT,
        STAGE_SEPARATION,
        STAGES,
        STATUS_COMPLETED,
        STATUS_STARTED,
        STATUS_WARNING,
        ProgressCallback,
        ProgressEvent,
        SeparationOutputCallback,
        process_track,
    )
    from .separator import StemSeparator


def __getattr__(name: str) -> Any:
    """Import a public name from its module the first time it is used."""
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{module}", __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list:
    return sorted(set(globals()) | set(_EXPORTS))
