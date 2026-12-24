"""Built-in provider adapter registration."""
from __future__ import annotations

import os

from providers import ProviderRegistry
from adapters.elevenlabs_music import ElevenLabsMusicAdapter


def build_provider_registry() -> ProviderRegistry:
    registry = ProviderRegistry()
    configured = any(
        os.getenv(name, "").strip()
        for name in ("ELEVENLABS_API_KEY", "AI_MUSIC_API_KEY", "AI_FULL_SONG_API_KEY")
    )
    if configured:
        registry.register(ElevenLabsMusicAdapter())
    return registry
