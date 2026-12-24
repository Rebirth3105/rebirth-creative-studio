"""ElevenLabs Scribe transcription adapter with validated native word timings."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from typing import Any, Mapping

import httpx

from providers import Capability, JobState, ProviderHealth, ProviderJob
from storage import S3MediaStorage

API_URL = "https://api.elevenlabs.io/v1/speech-to-text"
MAX_TRANSCRIPT_BYTES = 20 * 1024 * 1024
SUPPORTED_MIME = {"audio/mpeg", "audio/wav", "audio/x-wav", "audio/mp4", "audio/webm"}


def validate_scribe_response(data: Mapping[str, Any]) -> dict[str, Any]:
    text = data.get("text")
    words = data.get("words")
    if not isinstance(text, str) or not isinstance(words, list):
        raise ValueError("Scribe response is missing transcript text or word timing data.")
    duration = data.get("audio_duration_secs")
    if duration is not None and (not isinstance(duration, (int, float)) or duration <= 0):
        raise ValueError("Scribe returned an invalid audio duration.")
    normalized = []
    previous_start = 0.0
    for item in words:
        if not isinstance(item, dict):
            raise ValueError("Scribe returned a malformed word timing entry.")
        token = item.get("text")
        start, end = item.get("start"), item.get("end")
        kind = item.get("type", "word")
        if (not isinstance(token, str) or not token or kind not in {"word", "spacing", "audio_event"}
                or not isinstance(start, (int, float)) or not isinstance(end, (int, float))
                or start < 0 or end < start or (duration is not None and end > float(duration) + 0.25)
                or start + 0.001 < previous_start):
            raise ValueError("Scribe returned invalid or out-of-order word timestamps.")
        normalized.append({
            "text": token, "start": float(start), "end": float(end), "type": kind,
            **({"speaker_id": item["speaker_id"]} if isinstance(item.get("speaker_id"), str) else {}),
        })
        previous_start = float(start)
    if not normalized and text.strip():
        raise ValueError("Scribe returned text without word-level timestamps.")
    return {
        "text": text,
        "language_code": str(data.get("language_code") or ""),
        "language_probability": data.get("language_probability"),
        "audio_duration_secs": float(duration) if duration is not None else None,
        "words": normalized,
    }


class ElevenLabsTranscriptionAdapter:
    provider_id = "elevenlabs"
    capabilities = frozenset({Capability.TRANSCRIPTION})

    @staticmethod
    def _key() -> str:
        return (os.getenv("AI_TRANSCRIPTION_API_KEY", "").strip()
                or os.getenv("ELEVENLABS_API_KEY", "").strip())

    async def health_check(self) -> ProviderHealth:
        if not self._key():
            return ProviderHealth(False, "ElevenLabs transcription credential is missing.")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5)) as client:
                response = await client.get("https://api.elevenlabs.io/v1/models",
                                            headers={"xi-api-key": self._key()})
            return ProviderHealth(response.status_code == 200,
                                  "ElevenLabs authentication succeeded." if response.status_code == 200
                                  else "ElevenLabs authentication was rejected.")
        except httpx.HTTPError:
            return ProviderHealth(False, "ElevenLabs health check could not connect.")

    async def submit(self, capability: Capability, payload: Mapping[str, Any]) -> ProviderJob:
        if capability != Capability.TRANSCRIPTION:
            raise ValueError("Unsupported ElevenLabs transcription capability.")
        key = self._key()
        audio = payload.get("_source_audio_bytes")
        mime = str(payload.get("_source_audio_mime") or "")
        filename = str(payload.get("_source_audio_filename") or "source-audio")
        if not key:
            raise RuntimeError("ElevenLabs transcription credential is missing.")
        if not isinstance(audio, bytes) or not audio:
            raise ValueError("A verified private source audio asset is required.")
        if mime not in SUPPORTED_MIME:
            raise ValueError("The selected source audio format is not supported for transcription.")
        model = str(payload.get("model_id") or "scribe_v3")
        if model not in {"scribe_v2", "scribe_v3"}:
            raise ValueError("Unsupported Scribe model.")
        fields = {
            "model_id": model,
            "timestamps_granularity": "word",
            "tag_audio_events": "true",
            "diarize": "true" if payload.get("diarize") is True else "false",
        }
        language = payload.get("language_code")
        if language:
            if not isinstance(language, str) or not (2 <= len(language) <= 3) or not language.isalpha():
                raise ValueError("language_code must be a two- or three-letter language code.")
            fields["language_code"] = language.lower()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=10)) as client:
                response = await client.post(
                    API_URL, headers={"xi-api-key": key},
                    data=fields,
                    files={"file": (filename[:120], audio, mime)},
                )
        except httpx.HTTPError as exc:
            raise RuntimeError("ElevenLabs transcription request could not connect.") from exc
        if response.status_code != 200:
            raise RuntimeError(f"ElevenLabs Speech-to-Text API returned HTTP {response.status_code}.")
        try:
            transcript = validate_scribe_response(response.json())
        except (ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError("ElevenLabs returned an invalid transcription response.") from exc
        serialized = json.dumps(transcript, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(serialized) > MAX_TRANSCRIPT_BYTES:
            raise RuntimeError("The timestamped transcript exceeds the private artifact size limit.")
        owner = str(payload.get("_owner_id") or "")
        project = str(payload.get("_project_id") or "") or None
        if not owner:
            raise ValueError("Authenticated owner context is required.")
        storage = S3MediaStorage()
        stored = storage.put_bytes(owner, project, "transcript", "application/json", serialized)
        stored.update({
            "provider": self.provider_id, "model": model, "capability": capability.value,
            "word_count": sum(1 for item in transcript["words"] if item["type"] == "word"),
            "language_code": transcript["language_code"],
            "audio_duration_secs": transcript["audio_duration_secs"],
            "transcript_text": transcript["text"],
        })
        return ProviderJob(str(uuid.uuid4()), JobState.COMPLETED, 100, stored)

    async def get_job(self, provider_job_id: str, context: Mapping[str, Any] | None = None) -> ProviderJob:
        raise NotImplementedError("Scribe file transcription returns a synchronous result.")

    async def cancel(self, provider_job_id: str) -> bool:
        return False
