"""Server-side provider contracts and truthful capability discovery.

No provider is considered available merely because credentials are present. A
concrete adapter must be registered and pass its own health check before the
capability can be reported as available.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Protocol, runtime_checkable


class Capability(str, Enum):
    LYRICS = "lyrics"
    INSTRUMENTAL = "instrumental_music"
    FULL_SONG = "full_song_singing"
    SINGING_VOCALS = "singing_vocals"
    SPEECH = "speech_synthesis"
    AUDIO_SEPARATION = "audio_separation"
    AUDIO_ENHANCEMENT = "audio_enhancement"
    TEXT_TO_VIDEO = "text_to_video"
    IMAGE_TO_VIDEO = "image_to_video"
    AUDIO_TO_VIDEO = "audio_to_video"
    TRANSCRIPTION = "transcription"
    ALIGNMENT = "alignment"


class JobState(str, Enum):
    QUEUED = "QUEUED"
    VALIDATING = "VALIDATING"
    RUNNING = "RUNNING"
    POST_PROCESSING = "POST_PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class ProviderHealth:
    healthy: bool
    message: str


@dataclass(frozen=True)
class ProviderJob:
    provider_job_id: str
    state: JobState
    progress: float | None = None
    result: Mapping[str, Any] | None = None


@runtime_checkable
class ProviderAdapter(Protocol):
    """Contract implemented by a real provider-specific integration."""

    provider_id: str
    capabilities: frozenset[Capability]

    async def health_check(self) -> ProviderHealth: ...

    async def submit(self, capability: Capability, payload: Mapping[str, Any]) -> ProviderJob: ...

    async def get_job(self, provider_job_id: str, context: Mapping[str, Any] | None = None) -> ProviderJob: ...

    async def cancel(self, provider_job_id: str) -> bool: ...


PROVIDER_ENV: dict[Capability, tuple[str, str]] = {
    Capability.LYRICS: ("AI_LYRICS_PROVIDER", "AI_LYRICS_API_KEY"),
    Capability.INSTRUMENTAL: ("AI_MUSIC_PROVIDER", "AI_MUSIC_API_KEY"),
    Capability.FULL_SONG: ("AI_FULL_SONG_PROVIDER", "AI_FULL_SONG_API_KEY"),
    Capability.SINGING_VOCALS: ("AI_SINGING_PROVIDER", "AI_SINGING_API_KEY"),
    Capability.SPEECH: ("AI_SPEECH_PROVIDER", "AI_SPEECH_API_KEY"),
    Capability.AUDIO_SEPARATION: ("AI_AUDIO_SEPARATION_PROVIDER", "AI_AUDIO_SEPARATION_API_KEY"),
    Capability.AUDIO_ENHANCEMENT: ("AI_AUDIO_ENHANCEMENT_PROVIDER", "AI_AUDIO_ENHANCEMENT_API_KEY"),
    Capability.TEXT_TO_VIDEO: ("AI_VIDEO_PROVIDER", "AI_VIDEO_API_KEY"),
    Capability.IMAGE_TO_VIDEO: ("AI_IMAGE_TO_VIDEO_PROVIDER", "AI_IMAGE_TO_VIDEO_API_KEY"),
    Capability.AUDIO_TO_VIDEO: ("AI_AUDIO_TO_VIDEO_PROVIDER", "AI_AUDIO_TO_VIDEO_API_KEY"),
    Capability.TRANSCRIPTION: ("AI_TRANSCRIPTION_PROVIDER", "AI_TRANSCRIPTION_API_KEY"),
    Capability.ALIGNMENT: ("AI_ALIGNMENT_PROVIDER", "AI_ALIGNMENT_API_KEY"),
}


class ProviderRegistry:
    """Maps declared provider selections to installed, tested adapters."""

    def __init__(self, environ: Mapping[str, str] | None = None) -> None:
        import os
        self._environ = environ if environ is not None else os.environ
        self._adapters: dict[str, ProviderAdapter] = {}

    def register(self, adapter: ProviderAdapter) -> None:
        if not adapter.provider_id or adapter.provider_id.strip() != adapter.provider_id:
            raise ValueError("Provider adapter must have a non-empty normalized provider_id.")
        if adapter.provider_id in self._adapters:
            raise ValueError(f"Provider adapter already registered: {adapter.provider_id}")
        self._adapters[adapter.provider_id] = adapter

    def get_adapter(self, provider_id: str) -> ProviderAdapter | None:
        return self._adapters.get(provider_id)

    def status(self) -> list[dict[str, str | bool | list[str]]]:
        """Return safe metadata only; never include credentials or raw env values."""
        output: list[dict[str, str | bool | list[str]]] = []
        for capability, (provider_env, key_env) in PROVIDER_ENV.items():
            provider_id = self._environ.get(provider_env, "").strip()
            has_key = bool(self._environ.get(key_env, "").strip())
            provider_key = self._environ.get(f"{provider_id.upper()}_API_KEY", "").strip() if provider_id else ""
            provider_secret = self._environ.get(f"{provider_id.upper()}_API_SECRET", "").strip() if provider_id else ""
            if provider_id == "runway":
                provider_secret = provider_secret or self._environ.get("RUNWAYML_API_SECRET", "").strip()
            has_key = has_key or bool(provider_key) or bool(provider_secret)
            adapter = self._adapters.get(provider_id) if provider_id else None

            if not provider_id:
                state = "unconfigured"
                message = "No provider configured."
            elif not has_key:
                state = "missing_credentials"
                message = "Provider selected but its server-side credential is missing."
            elif provider_id == "elevenlabs" and capability in {Capability.TRANSCRIPTION, Capability.ALIGNMENT}:
                state = "configured_unverified"
                message = "Authenticated ElevenLabs transcription and forced-alignment routes are installed; live provider acceptance is still required."
            elif adapter is None:
                state = "adapter_unavailable"
                message = "Credentials are present, but no compatible provider adapter is installed."
            elif capability not in adapter.capabilities:
                state = "capability_unsupported"
                message = "The configured adapter does not support this capability."
            else:
                state = "configured_unverified"
                message = "Adapter is installed; live health check is required before use."

            output.append({
                "capability": capability.value,
                "provider": provider_id or "none",
                "state": state,
                "configured": bool(provider_id),
                "credential_present": has_key,
                "available": False,
                "message": message,
                "supported_capabilities": (
                    sorted(item.value for item in adapter.capabilities)
                    if adapter is not None else []
                ),
            })
        return output
