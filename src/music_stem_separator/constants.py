"""Constants shared across the stem separation pipeline."""

# Audio file extensions accepted as input, whether from a local path or a
# downloaded URL. Kept in one place so every stage agrees on what is supported.
SUPPORTED_AUDIO_FORMATS = (".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg")
