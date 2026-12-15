"""Legislative Yuan livestream monitor prototype (v4).

Pipeline: YouTube URL / local file -> ffmpeg 16kHz mono PCM -> VAD
segmentation -> mlx-whisper transcription -> keyword tier matching ->
SQLite storage -> console alerts. LLM relevance layer and LINE push are
intentionally not built yet (see README).
"""

__version__ = "0.11.0"
