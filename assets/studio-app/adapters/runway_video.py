"""Runway Dev PixVerse V7 text-to-video adapter.

Uses the real asynchronous Runway task API. User-approved cost is checked before
submission, tasks are polled using provider status only, and completed MP4 files
are copied into private S3-compatible storage.
"""
from __future__ import annotations

import os
import hashlib
import tempfile
from decimal import Decimal, ROUND_CEILING
from typing import Any, Mapping
from urllib.parse import urlparse

import httpx

from providers import Capability, JobState, ProviderHealth, ProviderJob
from storage import MAX_MEDIA_BYTES, S3MediaStorage


API_BASE = "https://api.dev.runwayml.com/v1"
API_VERSION = "2024-11-06"
CREDITS_PER_SECOND = {
    "480p": Decimal("3.552"),
    "720p": Decimal("7.104"),
    "1080p": Decimal("14.208"),
    "2k": Decimal("26.64"),
}


def estimate_runway_cost(duration: int, resolution: str = "720p") -> tuple[int, Decimal]:
    if not isinstance(duration, int) or not 3 <= duration <= 60:
        raise ValueError("PixVerse V7 duration must be between 3 and 60 seconds.")
    if resolution not in CREDITS_PER_SECOND:
        raise ValueError("Unsupported PixVerse V7 resolution.")
    credits = int((CREDITS_PER_SECOND[resolution] * duration).to_integral_value(rounding=ROUND_CEILING))
    return credits, Decimal(credits) / Decimal("100")


def build_runway_request(payload: Mapping[str, Any]) -> dict[str, Any]:
    prompt = str(payload.get("promptText") or payload.get("prompt") or "").strip()
    if not prompt or len(prompt.encode("utf-8")) > 2048:
        raise ValueError("Text-to-video prompt must contain 1–2048 UTF-8 bytes.")
    duration = payload.get("duration", 5)
    resolution = str(payload.get("resolution") or "720p")
    ratio = str(payload.get("ratio") or "16:9")
    if ratio not in {"16:9", "4:3", "3:2", "21:9", "1:1", "9:16", "3:4", "2:3"}:
        raise ValueError("Unsupported PixVerse V7 aspect ratio.")
    if not isinstance(duration, int) or not 3 <= duration <= 60:
        raise ValueError("PixVerse V7 duration must be between 3 and 60 seconds.")
    if resolution not in CREDITS_PER_SECOND:
        raise ValueError("Unsupported PixVerse V7 resolution.")
    request: dict[str, Any] = {
        "model": "pixverse_v7",
        "promptText": prompt,
        "ratio": ratio,
        "duration": duration,
        "resolution": resolution,
        "audio": bool(payload.get("audio", False)),
    }
    seed = payload.get("seed")
    if seed is not None:
        if not isinstance(seed, int) or not 0 <= seed <= 2147483647:
            raise ValueError("seed must be an integer from 0 to 2147483647.")
        request["seed"] = seed
    return request


def _allowed_output_host(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return False
    hostname = parsed.hostname.lower()
    configured = os.getenv("RUNWAY_OUTPUT_ALLOWED_HOSTS", "runwayml.com,runwayml.ai,cloudfront.net")
    allowed = [item.strip().lower().lstrip(".") for item in configured.split(",") if item.strip()]
    return any(hostname == domain or hostname.endswith("." + domain) for domain in allowed)


class RunwayTextToVideoAdapter:
    provider_id = "runway"
    capabilities = frozenset({Capability.TEXT_TO_VIDEO})

    @staticmethod
    def _api_key() -> str:
        return (os.getenv("AI_VIDEO_API_KEY", "").strip()
                or os.getenv("RUNWAYML_API_SECRET", "").strip())

    @staticmethod
    def _headers() -> dict[str, str]:
        key = RunwayTextToVideoAdapter._api_key()
        if not key:
            raise RuntimeError("Runway API credential is missing.")
        return {
            "Authorization": f"Bearer {key}",
            "X-Runway-Version": API_VERSION,
            "Content-Type": "application/json",
        }

    async def health_check(self) -> ProviderHealth:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0)) as client:
                response = await client.get(f"{API_BASE}/organization", headers=self._headers())
            if response.status_code == 200:
                return ProviderHealth(True, "Runway API authentication succeeded.")
            return ProviderHealth(False, "Runway API health check was rejected.")
        except (httpx.HTTPError, RuntimeError):
            return ProviderHealth(False, "Runway API health check could not connect.")

    async def submit(self, capability: Capability, payload: Mapping[str, Any]) -> ProviderJob:
        if capability != Capability.TEXT_TO_VIDEO:
            raise ValueError("Runway adapter supports text-to-video only.")
        owner_id = str(payload.get("_owner_id") or "")
        project_id = payload.get("_project_id")
        if not owner_id:
            raise ValueError("Authenticated owner context is required for media persistence.")

        request_body = build_runway_request(payload)
        credits, required_cost = estimate_runway_cost(
            request_body["duration"], request_body["resolution"]
        )
        approved_cost = Decimal(str(payload.get("_estimated_cost") or "0"))
        if approved_cost < required_cost:
            raise ValueError(
                f"Approved estimate is below current Runway estimate: USD {required_cost:.2f}."
            )

        storage = S3MediaStorage()
        storage.assert_ready()
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0)) as client:
            response = await client.post(
                f"{API_BASE}/text_to_video", headers=self._headers(), json=request_body
            )
        if response.status_code != 200:
            raise RuntimeError(f"Runway text-to-video API returned HTTP {response.status_code}.")
        data = response.json()
        task_id = data.get("id")
        if not task_id:
            raise RuntimeError("Runway response did not include a task ID.")
        provider_cost = (data.get("estimatedCost") or {}).get("credits")
        if provider_cost is not None and int(provider_cost) > credits:
            async with httpx.AsyncClient(timeout=15.0) as client:
                await client.delete(f"{API_BASE}/tasks/{task_id}", headers=self._headers())
            raise RuntimeError("Runway task estimate exceeded the user-approved credit estimate.")
        return ProviderJob(
            provider_job_id=str(task_id),
            state=JobState.QUEUED,
            result={
                "provider": self.provider_id,
                "model": request_body["model"],
                "capability": capability.value,
                "estimated_credits": credits,
                "estimated_cost_usd": str(required_cost),
                "duration_seconds": request_body["duration"],
                "resolution": request_body["resolution"],
                "ratio": request_body["ratio"],
            },
        )

    async def get_job(self, provider_job_id: str, context: Mapping[str, Any] | None = None) -> ProviderJob:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0)) as client:
            response = await client.get(
                f"{API_BASE}/tasks/{provider_job_id}", headers=self._headers()
            )
        if response.status_code != 200:
            raise RuntimeError(f"Runway task lookup returned HTTP {response.status_code}.")
        task = response.json()
        status = str(task.get("status") or "").upper()
        if status in {"PENDING", "THROTTLED"}:
            return ProviderJob(provider_job_id, JobState.QUEUED)
        if status == "RUNNING":
            progress = task.get("progress")
            return ProviderJob(provider_job_id, JobState.RUNNING,
                               progress=float(progress) if isinstance(progress, (int, float)) else None)
        if status in {"CANCELED", "CANCELLED"}:
            return ProviderJob(provider_job_id, JobState.CANCELLED)
        if status == "FAILED":
            return ProviderJob(provider_job_id, JobState.FAILED)
        if status != "SUCCEEDED":
            raise RuntimeError("Runway returned an unknown task state.")

        output = task.get("output")
        if not isinstance(output, list) or not output or not isinstance(output[0], str):
            raise RuntimeError("Runway completed without a downloadable video output.")
        if not _allowed_output_host(output[0]):
            raise RuntimeError("Runway output URL host is not on the configured allowlist.")
        owner_id = str((context or {}).get("_owner_id") or "")
        project_id = (context or {}).get("_project_id")
        if not owner_id:
            raise RuntimeError("Owner context is missing; refusing to store provider output.")
        content_type = "video/mp4"
        storage = S3MediaStorage()
        digest = hashlib.sha256()
        size_bytes = 0
        with tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024, mode="w+b") as media_file:
            async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0),
                                         follow_redirects=False) as client:
                async with client.stream("GET", output[0]) as media_response:
                    if media_response.status_code != 200:
                        raise RuntimeError("Runway video download failed.")
                    reported_type = media_response.headers.get("content-type", "video/mp4").split(";", 1)[0].lower()
                    if reported_type != "video/mp4":
                        raise RuntimeError("Runway output was not delivered as an MP4 video.")
                    async for chunk in media_response.aiter_bytes(1024 * 1024):
                        size_bytes += len(chunk)
                        if size_bytes > MAX_MEDIA_BYTES:
                            raise RuntimeError("Runway video exceeds the 500 MiB storage limit.")
                        digest.update(chunk)
                        media_file.write(chunk)
            media_file.seek(0)
            stored = storage.put_fileobj(
                owner_id, str(project_id) if project_id else None,
                "generated_video", content_type, media_file, size_bytes, digest.hexdigest(),
            )
        stored.update({
            "provider": self.provider_id,
            "provider_task_id": provider_job_id,
            "model": "pixverse_v7",
            "capability": Capability.TEXT_TO_VIDEO.value,
        })
        return ProviderJob(provider_job_id, JobState.COMPLETED, 100, stored)

    async def cancel(self, provider_job_id: str) -> bool:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.delete(
                f"{API_BASE}/tasks/{provider_job_id}", headers=self._headers()
            )
        # Runway warns that cancellation may not stop already-running compute or refund credits.
        return response.status_code in {204, 404}
