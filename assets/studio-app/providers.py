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


# Implementations are intentionally enumerated independently of credentials.
# A credential must never make an unfinished capability appear implemented.
IMPLEMENTED_PROVIDER_CAPABILITIES: dict[str, frozenset[Capability]] = {
    "openai": frozenset({Capability.LYRICS}),
    "elevenlabs": frozenset({
        Capability.INSTRUMENTAL, Capability.FULL_SONG, Capability.SPEECH,
        Capability.TRANSCRIPTION, Capability.ALIGNMENT,
    }),
    "runway": frozenset({Capability.TEXT_TO_VIDEO, Capability.IMAGE_TO_VIDEO}),
}

CAPABILITY_PRICING_ENV: dict[str, tuple[str, ...]] = {
    Capability.LYRICS.value: (
        "OPENAI_LYRICS_MODEL",
        "OPENAI_LYRICS_INPUT_USD_PER_MILLION_TOKENS",
        "OPENAI_LYRICS_OUTPUT_USD_PER_MILLION_TOKENS",
    ),
    Capability.INSTRUMENTAL.value: ("ELEVENLABS_MUSIC_COST_PER_MINUTE_USD",),
    Capability.FULL_SONG.value: ("ELEVENLABS_MUSIC_COST_PER_MINUTE_USD",),
    Capability.SPEECH.value: ("ELEVENLABS_TTS_COST_PER_1000_CHARS_USD",),
    Capability.TEXT_TO_VIDEO.value: (),
    Capability.IMAGE_TO_VIDEO.value: (),
    Capability.TRANSCRIPTION.value: ("ELEVENLABS_STT_COST_PER_MINUTE_USD",),
    Capability.ALIGNMENT.value: ("ELEVENLABS_ALIGNMENT_COST_PER_MINUTE_USD",),
}

def enrich_capability_status(
    rows: list[dict[str, Any]], environ: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Separate implementation, configuration, billing and operational readiness."""
    import os
    values = os.environ if environ is None else environ
    budget_raw = values.get("AI_USER_DAILY_BUDGET_USD", "").strip()
    try:
        budget_ready = bool(budget_raw) and float(budget_raw) > 0
    except (TypeError, ValueError):
        budget_ready = False

    storage_ready = (
        values.get("STORAGE_PROVIDER", "").strip().lower() == "s3"
        and all(values.get(name, "").strip() for name in (
            "S3_ENDPOINT_URL", "S3_REGION", "S3_BUCKET",
            "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY",
        ))
    )
    try:
        quota_ready = int(values.get("MAX_USER_STORAGE_BYTES", "0")) > 0
    except (TypeError, ValueError):
        quota_ready = False
    infrastructure_missing = [
        name for name in ("DATABASE_URL", "REDIS_URL") if not values.get(name, "").strip()
    ]
    if not storage_ready:
        infrastructure_missing.append("private S3-compatible storage")
    if not quota_ready:
        infrastructure_missing.append("MAX_USER_STORAGE_BYTES")

    all_implemented = set().union(*IMPLEMENTED_PROVIDER_CAPABILITIES.values())
    enriched: list[dict[str, Any]] = []
    for original in rows:
        item = dict(original)
        capability = str(item.get("capability", ""))
        provider = str(item.get("provider", "")).strip().lower()
        if provider in {"none", "null"}:
            provider = ""
        try:
            capability_enum = Capability(capability)
        except ValueError:
            capability_enum = None
        if capability_enum in {Capability.TRANSCRIPTION, Capability.ALIGNMENT}:
            implemented = True
            provider_supported = provider == "elevenlabs"
        else:
            implemented = capability_enum in all_implemented if capability_enum else False
            provider_supported = capability_enum in IMPLEMENTED_PROVIDER_CAPABILITIES.get(
                provider, frozenset()
            ) if capability_enum else False

        item["implementation_state"] = "implemented" if implemented else "unsupported"
        item["configuration_state"] = str(item.get("state", "unconfigured"))
        item["billing_model"] = "metered" if implemented else "not_applicable"
        missing_pricing = [
            name for name in CAPABILITY_PRICING_ENV.get(capability, ())
            if not values.get(name, "").strip()
        ]

        if not implemented:
            item["state"] = "unsupported"
            item["message"] = "No production adapter is registered for this capability."
        elif not provider:
            item["state"] = "unconfigured"
            item["message"] = "Select a supported provider before configuring credentials."
        elif not provider_supported:
            item["state"] = "adapter_unavailable"
            item["message"] = "This capability is implemented, but the selected provider has no compatible adapter."
        elif not item.get("credential_present"):
            item["state"] = "missing_credentials"
            item["message"] = "The installed provider requires a server-side API credential."
        elif missing_pricing:
            item["state"] = "pricing_unconfigured"
            item["message"] = "Provider pricing is not configured; generation remains blocked."
        elif not budget_ready:
            item["state"] = "paid_generation_disabled"
            item["message"] = "No positive daily user budget is configured; metered generation is disabled."
        elif infrastructure_missing:
            item["state"] = "infrastructure_blocked"
            item["message"] = "Required job, database, quota or private media storage is not ready."
        else:
            item["state"] = "configured_unverified"
            item["message"] = "Configuration gates pass; a live provider health check and real job acceptance are still required."

        item["available"] = False
        item["billing_ready"] = bool(
            implemented and provider_supported and budget_ready
            and not missing_pricing and not infrastructure_missing
        )
        item["missing_pricing"] = missing_pricing
        item["missing_infrastructure"] = list(infrastructure_missing) if implemented else []
        enriched.append(item)
    return enriched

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
