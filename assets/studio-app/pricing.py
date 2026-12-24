"""Server-side generation cost estimates; never trust client-supplied prices."""
from __future__ import annotations

import math
import os
from decimal import Decimal, ROUND_CEILING
from typing import Any, Mapping

from adapters.elevenlabs_music import build_music_request
from adapters.openai_lyrics import build_lyrics_prompt
from adapters.runway_video import build_runway_request, estimate_runway_cost
from providers import Capability


def _decimal_env(name: str) -> Decimal:
    raw = os.getenv(name, "").strip()
    if not raw:
        raise RuntimeError(f"{name} must be configured before paid generation can be estimated.")
    try:
        value = Decimal(raw)
    except Exception:
        raise RuntimeError(f"{name} must be a valid decimal amount.")
    if value < 0:
        raise RuntimeError(f"{name} cannot be negative.")
    return value


def _margin() -> Decimal:
    try:
        value = Decimal(os.getenv("AI_COST_ESTIMATE_MARGIN", "1.20"))
    except Exception:
        raise RuntimeError("AI_COST_ESTIMATE_MARGIN must be a decimal multiplier.")
    if not Decimal("1.0") <= value <= Decimal("3.0"):
        raise RuntimeError("AI_COST_ESTIMATE_MARGIN must be between 1.0 and 3.0.")
    return value


def estimate_job_cost(provider_id: str, capability: Capability,
                      payload: Mapping[str, Any]) -> tuple[Decimal, dict[str, Any]]:
    margin = _margin()
    if provider_id == "runway" and capability == Capability.TEXT_TO_VIDEO:
        request = build_runway_request(payload)
        credits, base = estimate_runway_cost(request["duration"], request["resolution"])
        return base.quantize(Decimal("0.0001")), {
            "model": request["model"], "credits": credits,
            "duration_seconds": request["duration"], "resolution": request["resolution"],
            "pricing_basis": "Runway Dev credit schedule",
        }

    if provider_id == "openai" and capability == Capability.LYRICS:
        prompt = build_lyrics_prompt(payload)
        model = os.getenv("OPENAI_LYRICS_MODEL", "").strip()
        if not model:
            raise RuntimeError("OPENAI_LYRICS_MODEL must be configured.")
        input_rate = _decimal_env("OPENAI_LYRICS_INPUT_USD_PER_MILLION_TOKENS")
        output_rate = _decimal_env("OPENAI_LYRICS_OUTPUT_USD_PER_MILLION_TOKENS")
        max_output = int(os.getenv("OPENAI_LYRICS_MAX_OUTPUT_TOKENS", "5000"))
        if not 100 <= max_output <= 20000:
            raise RuntimeError("OPENAI_LYRICS_MAX_OUTPUT_TOKENS must be between 100 and 20000.")
        input_tokens = math.ceil(len(prompt) / 4) + 128
        base = (
            Decimal(input_tokens) * input_rate
            + Decimal(max_output) * output_rate
        ) / Decimal("1000000")
        estimate = (base * margin).quantize(Decimal("0.0001"), rounding=ROUND_CEILING)
        return estimate, {
            "model": model, "estimated_input_tokens": input_tokens,
            "reserved_output_tokens": max_output,
            "pricing_basis": "Configured per-token model rates plus estimate margin",
        }

    if provider_id == "elevenlabs" and capability == Capability.TRANSCRIPTION:
        duration = payload.get("duration_seconds")
        if not isinstance(duration, (int, float)) or not 0.1 <= float(duration) <= 54000:
            raise ValueError("A source duration estimate between 0.1 seconds and 15 hours is required.")
        rate = _decimal_env("ELEVENLABS_STT_COST_PER_MINUTE_USD")
        base = Decimal(str(duration)) / Decimal("60") * rate
        estimate = (base * margin).quantize(Decimal("0.0001"), rounding=ROUND_CEILING)
        return estimate, {
            "model": str(payload.get("model_id") or "scribe_v3"),
            "duration_seconds": float(duration),
            "timestamps_granularity": "word",
            "pricing_basis": "Operator-configured effective Scribe rate per audio minute plus estimate margin; actual billing may differ.",
        }

    if provider_id == "elevenlabs" and capability == Capability.SPEECH:
        text = str(payload.get("text") or "").strip()
        if not text or len(text) > 5000:
            raise ValueError("Speech text must contain 1–5000 characters.")
        rate = _decimal_env("ELEVENLABS_TTS_COST_PER_1000_CHARS_USD")
        base = Decimal(len(text)) / Decimal("1000") * rate
        estimate = (base * margin).quantize(Decimal("0.0001"), rounding=ROUND_CEILING)
        return estimate, {
            "model": str(payload.get("model_id") or "eleven_multilingual_v2"),
            "voice_id": str(payload.get("voice_id") or ""),
            "characters": len(text),
            "pricing_basis": "Operator-configured effective plan cost per 1,000 characters plus estimate margin",
        }

    if provider_id == "elevenlabs" and capability in {Capability.INSTRUMENTAL, Capability.FULL_SONG}:
        request = build_music_request(capability, payload)
        if capability == Capability.INSTRUMENTAL:
            duration_ms = int(request["music_length_ms"])
        else:
            duration_ms = sum(int(chunk["duration_ms"]) for chunk in request["composition_plan"]["chunks"])
        rate = _decimal_env("ELEVENLABS_MUSIC_COST_PER_MINUTE_USD")
        base = Decimal(duration_ms) / Decimal("60000") * rate
        estimate = (base * margin).quantize(Decimal("0.0001"), rounding=ROUND_CEILING)
        return estimate, {
            "model": request["model_id"], "duration_seconds": duration_ms / 1000,
            "effective_rate_usd_per_minute": str(rate),
            "pricing_basis": "Operator-configured effective plan cost plus estimate margin",
        }

    raise RuntimeError("No verified cost estimator is configured for this provider capability.")
