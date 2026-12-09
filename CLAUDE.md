# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a Python music stem separation application that extracts drums, bass, vocals, and other instruments from MP3 files or Spotify tracks using AI models (Demucs). The core pipeline (input handling, Demucs separation, stem enhancement, output organization) and CLI are implemented, with a pytest test suite.

## Development Commands

UV-based commands:

```bash
# Environment setup (installs runtime + dev dependencies)
uv sync --extra dev

# Testing
uv run pytest                              # Run all tests
uv run pytest tests/test_separator.py      # Run specific test file
uv run pytest --cov=music_stem_separator   # Run with coverage

# Code quality
uv run black src/ tests/         # Format code
uv run ruff check src/ tests/    # Lint code

# Main application
uv run stem-separator song.mp3                            # Process local MP3
uv run stem-separator "https://open.spotify.com/track/..."  # Process Spotify track
uv run stem-separator "https://example.com/audio.mp3"     # Process a direct audio URL
```

## Architecture

The application lives under `src/music_stem_separator/` and is wired together by
`pipeline.py:process_track`, which runs the pipeline: input → separate → (optional)
enhance → organize → report, then removes its private working directory.

It is both a CLI and a library. `process_track` is the public entry point for
other Python programs (re-exported from the package `__init__`, which loads its
exports lazily so `import music_stem_separator` stays cheap). Library code must
never print, call `click`, exit, or load `.env`: report progress through the
`on_progress` (`ProgressEvent`) / `on_separation_output` callbacks and logging,
and let `cli.py` decide what to show.

- **pipeline.py** - `process_track` orchestrator, `ProgressEvent` and stage/status constants
- **cli.py** - Click CLI entry point: a thin wrapper that loads `.env`, sets up logging, and prints `process_track`'s progress events and result
- **input_processor.py** - Detects/validates input type (local file, Spotify URL, direct audio URL) and routes accordingly
- **separator.py** - Demucs wrapper; shells out to `python -m demucs.separate` (with a timeout, progress forwarded to an optional `output_callback`, auto-detected device: cuda → mps → cpu) and discovers the stems Demucs actually produced
- **spotify_handler.py** - Spotify track download via spotdl; also exposes module-level `is_spotify_url` / `extract_track_id` helpers reused by the input processor
- **url_downloader.py** - Downloads direct audio URLs with an SSRF guard (blocks non-public hosts, re-checked on every redirect hop) and a max-size cap; a single GET decides audio-ness (no HEAD probe)
- **constants.py** - `SUPPORTED_AUDIO_FORMATS`, the one list of accepted input extensions
- **stem_processor.py** - Opt-in enhancement (`--enhance`): gentle high-shelf brightening (skipped for bass/drums) and short fades. Audio is channels-first with time on the last axis; stereo is preserved and all stems share one gain so they still sum to the mix
- **output_manager.py** - Output directory structure, file organization, metadata, and summary report

The console entry point is `stem-separator` (defined in `pyproject.toml`).

## Key Technologies

- **Demucs** - AI-powered audio source separation
- **UV** - Python package and environment management
- **librosa** - Audio processing library
- **spotdl** - Spotify track downloading
- **click** - CLI framework
- **python-dotenv** - Loads Spotify credentials from a local `.env` at CLI startup
- **pytest** - Testing framework

## Development Approach

- pytest test suite (currently ~87% coverage). Tests prefer real behaviour over mocks:
  the separator tests swap the Demucs command for a small real subprocess
  (`_build_command`), the URL downloader tests use a local HTTP server, and
  `uv run pytest -m integration` runs the real model (excluded by default)
- Modular design for easy extension and model swapping
- Supports multiple Demucs models, including those with non-standard stem counts
  (e.g. `htdemucs_6s` produces 6 stems) — stems are discovered dynamically rather
  than assumed to be drums/bass/vocals/other
- Processing target: under 2 minutes per average song (the separation step is
  bounded by a configurable `--timeout`, default 1800s)

## Output Structure

Stems are written to `output/<track_name>/stems/` as individual WAV files (one per
separated stem), with a `metadata.json` in the track directory. Intermediate files
live in a private `tempfile.mkdtemp` directory outside the output directory and are
removed afterward; never use fixed-name working directories inside the output
directory (they used to be `rmtree`d, which could delete a user's own folder).

## Notes for Future Changes

- Spotify credentials are read lazily at download time from `SPOTIFY_CLIENT_ID` /
  `SPOTIFY_CLIENT_SECRET` (auto-loaded from `.env`); never commit `.env`.
- Enhancement is off by default. Do not reintroduce per-stem peak normalisation or
  mono loading (`librosa.load` defaults to mono): both silently degraded every
  output until December 2026.
- Demucs must stay >= 4.1.0: 4.0.1 saves audio through torchaudio, which needs
  torchcodec from torchaudio 2.9 on and fails without it. Only
  `uv run pytest -m integration` catches that kind of break, so run it after any
  torch/demucs/numpy bump.
- Intel macOS is not supported (dropped December 2026): the newest torch built
  for it is 2.2.2, which has unfixable security advisories. `[tool.uv]
  environments` in `pyproject.toml` keeps it out of the lockfile; don't add a
  platform-specific torch range back.
- spotdl >= 4.6 defaults to an unofficial Spotify client; `SpotifyHandler` passes
  `use_official_api=True` to keep using the official Web API with the user's
  credentials.
- spotdl's Spotify client is a process-wide singleton; `SpotifyHandler` shares one
  `Spotdl` instance and repoints its output template per download.
- `URLDownloader` intentionally blocks private/loopback/link-local hosts. Pass
  `allow_private_hosts=True` only for trusted/local testing.
- Spotify downloads go through spotdl → yt-dlp (YouTube Music / YouTube). The
  SoundCloud provider is deliberately excluded (its client_id scrape is broken).
  Audio providers can be overridden with `STEMBLER_AUDIO_PROVIDERS`. If downloads
  start failing with "YT-DLP download error", bump yt-dlp
  (`uv lock --upgrade-package yt-dlp && uv sync`) — it is pinned directly in
  `pyproject.toml` for this reason.