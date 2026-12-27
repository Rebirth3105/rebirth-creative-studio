"""Built-in provider adapter registration."""
from __future__ import annotations

from providers import ProviderRegistry
from adapters.elevenlabs_music import ElevenLabsMusicAdapter
from adapters.openai_lyrics import OpenAIResponsesLyricsAdapter
from adapters.runway_video import RunwayTextToVideoAdapter


def build_provider_registry() -> ProviderRegistry:
    """Register implemented adapters independently of credential availability.

    Credentials are checked by ProviderRegistry.status() and again at request
    submission. Missing credentials must never be misreported as a missing
    adapter, and registering an adapter does not make paid generation available.
    """
    registry = ProviderRegistry()
    registry.register(ElevenLabsMusicAdapter())
    registry.register(RunwayTextToVideoAdapter())
    registry.register(OpenAIResponsesLyricsAdapter())
    return registry
