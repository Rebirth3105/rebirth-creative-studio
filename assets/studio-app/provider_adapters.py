"""Built-in provider adapter registration."""
from __future__ import annotations

import os

from providers import ProviderRegistry
from adapters.elevenlabs_music import ElevenLabsMusicAdapter
from adapters.openai_lyrics import OpenAIResponsesLyricsAdapter
from adapters.runway_video import RunwayTextToVideoAdapter
from adapters.elevenlabs_transcription import ElevenLabsTranscriptionAdapter


def build_provider_registry() -> ProviderRegistry:
    registry = ProviderRegistry()
    configured = any(
        os.getenv(name, "").strip()
        for name in ("ELEVENLABS_API_KEY", "AI_MUSIC_API_KEY", "AI_FULL_SONG_API_KEY", "AI_SPEECH_API_KEY", "AI_TRANSCRIPTION_API_KEY")
    )
    if configured:
        registry.register(ElevenLabsMusicAdapter())
    if (os.getenv('AI_TRANSCRIPTION_API_KEY', '').strip()
            or os.getenv('ELEVENLABS_API_KEY', '').strip()):
        registry.register(ElevenLabsTranscriptionAdapter())
    if os.getenv("AI_VIDEO_API_KEY", "").strip() or os.getenv("RUNWAYML_API_SECRET", "").strip():
        registry.register(RunwayTextToVideoAdapter())
    if os.getenv("AI_LYRICS_API_KEY", "").strip() or os.getenv("OPENAI_API_KEY", "").strip():
        registry.register(OpenAIResponsesLyricsAdapter())
    return registry
