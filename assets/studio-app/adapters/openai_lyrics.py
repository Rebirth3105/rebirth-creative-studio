"""OpenAI Responses API adapter for structured song lyrics."""
from __future__ import annotations

import json
import os
from typing import Any, Mapping

import httpx

from providers import Capability, JobState, ProviderHealth, ProviderJob


API_BASE = "https://api.openai.com/v1"
LYRICS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "title": {"type": "string"},
        "language": {"type": "string"},
        "tempo_bpm": {"type": "integer"},
        "key": {"type": "string"},
        "structure": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "section": {
                        "type": "string",
                        "enum": ["intro", "verse_1", "pre_chorus", "chorus",
                                 "verse_2", "bridge", "outro", "harmony", "ad_libs"],
                    },
                    "lyrics": {"type": "string"},
                    "performance_notes": {"type": "string"},
                },
                "required": ["section", "lyrics", "performance_notes"],
            },
        },
        "lyrics": {"type": "string"},
        "production_notes": {"type": "string"},
    },
    "required": ["title", "language", "tempo_bpm", "key", "structure", "lyrics", "production_notes"],
}


def build_lyrics_prompt(payload: Mapping[str, Any]) -> str:
    idea = str(payload.get("idea") or payload.get("prompt") or "").strip()
    if not idea or len(idea) > 4000:
        raise ValueError("Song idea must contain 1–4000 characters.")
    genre = str(payload.get("genre") or "Afrobeats").strip()
    mood = str(payload.get("mood") or "uplifting").strip()
    language = str(payload.get("language") or "English").strip()
    vocal = str(payload.get("vocal_direction") or "expressive lead vocal").strip()
    tempo = payload.get("tempo_bpm")
    if tempo is not None and (not isinstance(tempo, int) or not 40 <= tempo <= 240):
        raise ValueError("Tempo must be an integer from 40 to 240 BPM.")
    key = str(payload.get("key") or "artist's choice").strip()
    tempo_text = f"{tempo} BPM" if tempo is not None else "choose a suitable tempo"
    return (
        "Write original, performable song lyrics. Do not imitate a named living artist, "
        "copy existing lyrics, or include copyrighted song quotations. Return only the "
        "required structured JSON. Create a coherent complete song with intro, verse_1, "
        "pre_chorus, chorus, verse_2, bridge, and outro sections. Add harmony and ad_libs "
        "sections where musically appropriate. Make the chorus memorable, maintain a "
        "consistent narrative, use natural phrasing, and include performance notes. "
        "The output must be lyrics for melodic singing, not a spoken-word or TTS script.\n\n"
        f"Song idea: {idea}\nGenre: {genre}\nMood: {mood}\nLanguage: {language}\n"
        f"Vocal direction: {vocal}\nTempo: {tempo_text}\nKey: {key}"
    )


def validate_lyrics_result(result: Mapping[str, Any]) -> dict[str, Any]:
    required_sections = {"intro", "verse_1", "pre_chorus", "chorus", "verse_2", "bridge", "outro"}
    structure = result.get("structure")
    if not isinstance(structure, list):
        raise ValueError("Lyrics provider returned no structured sections.")
    actual = {str(item.get("section", "")).lower() for item in structure if isinstance(item, dict)}
    missing = required_sections - actual
    if missing:
        raise ValueError("Lyrics provider omitted required song sections.")
    lyrics = str(result.get("lyrics") or "").strip()
    if not lyrics:
        raise ValueError("Lyrics provider returned empty lyrics.")
    return {
        "title": str(result.get("title") or "Untitled Song"),
        "language": str(result.get("language") or "English"),
        "tempo_bpm": int(result.get("tempo_bpm") or 100),
        "key": str(result.get("key") or "unspecified"),
        "structure": structure,
        "lyrics": lyrics,
        "production_notes": str(result.get("production_notes") or ""),
    }


class OpenAIResponsesLyricsAdapter:
    provider_id = "openai"
    capabilities = frozenset({Capability.LYRICS})

    @staticmethod
    def _api_key() -> str:
        return os.getenv("AI_LYRICS_API_KEY", "").strip() or os.getenv("OPENAI_API_KEY", "").strip()

    @staticmethod
    def _model() -> str:
        return os.getenv("OPENAI_LYRICS_MODEL", "").strip()

    async def health_check(self) -> ProviderHealth:
        key, model = self._api_key(), self._model()
        if not key or not model:
            return ProviderHealth(False, "OpenAI lyrics key or model is not configured.")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0)) as client:
                response = await client.get(f"{API_BASE}/models", headers={"Authorization": f"Bearer {key}"})
            if response.status_code == 200:
                available = {item.get("id") for item in response.json().get("data", [])}
                if model in available:
                    return ProviderHealth(True, "OpenAI API authentication and configured model check succeeded.")
                return ProviderHealth(False, "Configured OpenAI lyrics model is not available to this API project.")
            return ProviderHealth(False, "OpenAI API health check was rejected.")
        except httpx.HTTPError:
            return ProviderHealth(False, "OpenAI API health check could not connect.")

    async def submit(self, capability: Capability, payload: Mapping[str, Any]) -> ProviderJob:
        if capability != Capability.LYRICS:
            raise ValueError("OpenAI lyrics adapter supports lyrics only.")
        key, model = self._api_key(), self._model()
        if not key or not model:
            raise RuntimeError("OpenAI lyrics credentials or model are not configured.")
        prompt = build_lyrics_prompt(payload)
        body = {
            "model": model,
            "input": [
                {"role": "system", "content": "You are a professional songwriter and lyric editor."},
                {"role": "user", "content": prompt},
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "rebirth_song_lyrics",
                    "strict": True,
                    "schema": LYRICS_SCHEMA,
                }
            },
            "max_output_tokens": int(os.getenv("OPENAI_LYRICS_MAX_OUTPUT_TOKENS", "5000")),
            "store": False,
        }
        async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
            response = await client.post(
                f"{API_BASE}/responses",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=body,
            )
        if response.status_code != 200:
            raise RuntimeError(f"OpenAI Responses API returned HTTP {response.status_code}.")
        data = response.json()
        if data.get("status") != "completed":
            raise RuntimeError("OpenAI lyrics response was incomplete or refused.")
        text_output = None
        for item in data.get("output", []):
            if item.get("type") != "message":
                continue
            for content in item.get("content", []):
                if content.get("type") == "refusal":
                    raise RuntimeError("OpenAI refused the lyrics request.")
                if content.get("type") == "output_text":
                    text_output = content.get("text")
                    break
        if not text_output:
            raise RuntimeError("OpenAI response contained no structured lyrics.")
        parsed = validate_lyrics_result(json.loads(text_output))
        parsed.update({
            "provider": self.provider_id,
            "model": model,
            "provider_response_id": data.get("id"),
            "token_usage": data.get("usage") or {},
            "capability": capability.value,
        })
        return ProviderJob(
            provider_job_id=str(data.get("id") or "openai-response"),
            state=JobState.COMPLETED,
            progress=100,
            result=parsed,
        )

    async def get_job(self, provider_job_id: str, context: Mapping[str, Any] | None = None) -> ProviderJob:
        raise NotImplementedError("OpenAI Responses call completes synchronously inside the worker.")

    async def cancel(self, provider_job_id: str) -> bool:
        return False
