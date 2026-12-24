"""Real ElevenLabs Music API adapter.

This adapter supports instrumental output and complete songs with sung lyrics.
It deliberately does not claim to produce isolated vocal stems. Generated
media is immediately stored in private S3-compatible storage; no temp disk URL
is returned to the browser.
"""
from __future__ import annotations

import os
import uuid
import hashlib
import tempfile
from typing import Any, Mapping

import httpx

from providers import Capability, JobState, ProviderHealth, ProviderJob
from storage import MAX_MEDIA_BYTES, S3MediaStorage


API_BASE = "https://api.elevenlabs.io/v1"


def build_music_request(capability: Capability, payload: Mapping[str, Any]) -> dict[str, Any]:
    model_id = str(payload.get("model_id") or "music_v2_5")
    if model_id not in {"music_v2", "music_v2_5"}:
        raise ValueError("ElevenLabs composition-plan generation requires music_v2 or music_v2_5.")

    if capability == Capability.INSTRUMENTAL:
        prompt = str(payload.get("prompt") or "").strip()
        length = payload.get("music_length_ms")
        if not prompt or len(prompt) > 4100:
            raise ValueError("Instrumental generation requires a prompt of 1–4100 characters.")
        if not isinstance(length, int) or not 3000 <= length <= 600000:
            raise ValueError("music_length_ms must be between 3000 and 600000.")
        return {
            "prompt": prompt,
            "music_length_ms": length,
            "model_id": model_id,
            "force_instrumental": True,
        }

    if capability == Capability.FULL_SONG:
        plan = payload.get("composition_plan")
        chunks = plan.get("chunks") if isinstance(plan, dict) else None
        if not isinstance(chunks, list) or not chunks or len(chunks) > 30:
            raise ValueError("Full-song generation requires a composition plan with 1–30 chunks.")
        total_duration = 0
        has_lyrics = False
        has_sung_vocal_direction = False
        for chunk in chunks:
            if not isinstance(chunk, dict):
                raise ValueError("Every composition chunk must be an object.")
            text = str(chunk.get("text") or "").strip()
            duration = chunk.get("duration_ms")
            if not isinstance(duration, int) or not 3000 <= duration <= 120000:
                raise ValueError("Each composition chunk must be 3000–120000 ms.")
            total_duration += duration
            has_lyrics = has_lyrics or bool(text and not (text.startswith("[") and "]" in text and len(text) < 20))
            styles = chunk.get("positive_styles") or []
            if not isinstance(styles, list) or any(not isinstance(item, str) for item in styles):
                raise ValueError("positive_styles must be a list of strings.")
            joined = " ".join(styles).lower()
            if any(token in joined for token in ("singing", "sung", "vocals", "vocalist", "singer")):
                has_sung_vocal_direction = True
            if any(token in joined for token in ("spoken voiceover", "text to speech", "speech synthesis")):
                raise ValueError("Spoken voiceover is not accepted as a substitute for sung vocals.")
        if not 3000 <= total_duration <= 600000:
            raise ValueError("Total composition duration must be between 3000 and 600000 ms.")
        if not has_lyrics:
            raise ValueError("A complete sung song requires lyric text in its composition plan.")
        if not has_sung_vocal_direction:
            raise ValueError("At least one section must explicitly request singing vocals.")
        return {"composition_plan": plan, "model_id": model_id}

    raise ValueError("ElevenLabs Music adapter does not support this capability.")


class ElevenLabsMusicAdapter:
    provider_id = "elevenlabs"
    capabilities = frozenset({Capability.INSTRUMENTAL, Capability.FULL_SONG})

    @staticmethod
    def _api_key(capability: Capability | None = None) -> str:
        candidates = []
        if capability is None:
            candidates.extend([os.getenv("AI_MUSIC_API_KEY", ""), os.getenv("AI_FULL_SONG_API_KEY", "")])
        if capability == Capability.INSTRUMENTAL:
            candidates.append(os.getenv("AI_MUSIC_API_KEY", ""))
        elif capability == Capability.FULL_SONG:
            candidates.append(os.getenv("AI_FULL_SONG_API_KEY", ""))
        candidates.append(os.getenv("ELEVENLABS_API_KEY", ""))
        return next((item.strip() for item in candidates if item and item.strip()), "")

    async def health_check(self) -> ProviderHealth:
        key = self._api_key()
        if not key:
            return ProviderHealth(False, "ElevenLabs API key is not configured.")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0)) as client:
                response = await client.get(f"{API_BASE}/models", headers={"xi-api-key": key})
            if response.status_code == 200:
                return ProviderHealth(True, "ElevenLabs API authentication succeeded.")
            return ProviderHealth(False, "ElevenLabs API health check was rejected.")
        except httpx.HTTPError:
            return ProviderHealth(False, "ElevenLabs API health check could not connect.")

    async def submit(self, capability: Capability, payload: Mapping[str, Any]) -> ProviderJob:
        key = self._api_key(capability)
        if not key:
            raise RuntimeError("ElevenLabs API credential is missing.")
        owner_id = str(payload.get("_owner_id") or "")
        project_id = payload.get("_project_id")
        if not owner_id:
            raise ValueError("Authenticated owner context is required for media persistence.")
        request_body = build_music_request(capability, payload)
        storage = S3MediaStorage()
        storage.assert_ready()
        kind = "instrumental" if capability == Capability.INSTRUMENTAL else "mix"
        digest = hashlib.sha256()
        size_bytes = 0
        song_id = None
        content_type = "audio/mpeg"
        with tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024, mode="w+b") as audio_file:
            async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
                async with client.stream(
                    "POST", f"{API_BASE}/music",
                    headers={"xi-api-key": key, "Content-Type": "application/json"},
                    json=request_body,
                ) as response:
                    if response.status_code != 200:
                        # Never propagate raw vendor bodies or headers; they may contain sensitive data.
                        raise RuntimeError(f"ElevenLabs Music API returned HTTP {response.status_code}.")
                    content_type = response.headers.get("content-type", "audio/mpeg").split(";", 1)[0].lower()
                    song_id = response.headers.get("song-id")
                    async for chunk in response.aiter_bytes(1024 * 1024):
                        size_bytes += len(chunk)
                        if size_bytes > MAX_MEDIA_BYTES:
                            raise RuntimeError("Generated audio exceeds the 500 MiB storage limit.")
                        digest.update(chunk)
                        audio_file.write(chunk)
            audio_file.seek(0)
            stored = storage.put_fileobj(
                owner_id, str(project_id) if project_id else None,
                kind, content_type, audio_file, size_bytes, digest.hexdigest(),
            )
        stored.update({
            "provider": self.provider_id,
            "provider_song_id": song_id,
            "model": request_body["model_id"],
            "capability": capability.value,
        })
        return ProviderJob(
            provider_job_id=response.headers.get("song-id") or str(uuid.uuid4()),
            state=JobState.COMPLETED,
            progress=100,
            result=stored,
        )

    async def get_job(self, provider_job_id: str, context: Mapping[str, Any] | None = None) -> ProviderJob:
        raise NotImplementedError("ElevenLabs Music compose is a synchronous response API.")

    async def cancel(self, provider_job_id: str) -> bool:
        return False
