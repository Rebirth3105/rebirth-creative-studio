from fastapi import FastAPI, UploadFile, File, HTTPException, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from starlette.background import BackgroundTask
import os
import logging
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from pathlib import Path
from provider_adapters import build_provider_registry
from auth_routes import router as auth_router, get_current_user, require_csrf, _rate_limit
from projects import router as projects_router
from jobs import router as jobs_router
from assets import router as assets_router
from transcription import router as transcription_router, _api_key as speech_api_key
from startup_config import validate_startup_configuration
from storage import S3MediaStorage
import tempfile
import subprocess
import shutil
import re

ROOT = Path(__file__).parent

app = FastAPI(title="REBIRTH Creative Studio")

app.include_router(auth_router)
app.include_router(projects_router)
app.include_router(jobs_router)
app.include_router(assets_router)
app.include_router(transcription_router)
allowed_origins = [origin.strip() for origin in os.getenv("ALLOWED_ORIGINS", "").split(",") if origin.strip()]
if allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Requested-With"],
    )


@app.on_event("startup")
async def validate_runtime_configuration():
    for warning in validate_startup_configuration():
        logging.getLogger("rebirth.config").warning(warning)
    # Non-fatal storage probe: report safe network diagnostics without credentials.
    storage = None
    try:
        storage = S3MediaStorage()
        storage.assert_ready()
        logging.getLogger("rebirth.storage").info("Private S3 storage startup probe passed.")
    except Exception as exc:
        response = getattr(exc, "response", {}) or {}
        error = response.get("Error", {}) if isinstance(response, dict) else {}
        metadata = response.get("ResponseMetadata", {}) if isinstance(response, dict) else {}
        endpoint_host = "unavailable"
        bucket_host = "unavailable"
        dns_result = "not_checked"
        dns_error = "none"
        try:
            from urllib.parse import urlsplit
            import socket
            endpoint = storage.config.endpoint_url if storage else None
            endpoint_host = urlsplit(endpoint).hostname if endpoint else "default"
            if endpoint_host and endpoint_host != "default":
                bucket_host = f"{storage.config.bucket}.{endpoint_host}"
                socket.getaddrinfo(bucket_host, 443, type=socket.SOCK_STREAM)
                dns_result = "resolved"
            else:
                dns_result = "no_custom_endpoint"
        except Exception as dns_exc:
            dns_result = "failed"
            dns_error = type(dns_exc).__name__
        cause = getattr(exc, "__cause__", None)
        logging.getLogger("rebirth.storage").warning(
            "Private S3 startup probe failed: exception=%s code=%s http_status=%s "
            "endpoint_host=%s bucket_host=%s bucket_dns=%s dns_error=%s cause=%s",
            type(exc).__name__, error.get("Code", "unavailable"),
            metadata.get("HTTPStatusCode", "unavailable"), endpoint_host,
            bucket_host, dns_result, dns_error,
            type(cause).__name__ if cause else "unavailable",
        )
    # Recovery is best-effort: local/free mode can run without PostgreSQL/Redis.
    # The scanner only requeues stale render records and skips active RQ jobs.
    from render_recovery import reconcile_on_startup
    reconcile_on_startup()

app.mount(
    "/static",
    StaticFiles(directory=ROOT / "static"),
    name="static"
)


# ---------------- HOME PAGE ----------------

@app.get("/", response_class=HTMLResponse)
def home():
    return (ROOT / "index.html").read_text(encoding="utf-8")


# ---------------- HEALTH CHECK ----------------

@app.get("/api/health/storage")
def storage_health():
    """Non-secret readiness probe for the configured private S3-compatible bucket."""
    try:
        S3MediaStorage().assert_ready()
        return {"status": "ok", "private_storage": "available"}
    except Exception as exc:
        # Never return endpoint, bucket, credentials, or provider response details.
        logging.getLogger("rebirth.storage").warning(
            "Private storage readiness probe failed (%s).", type(exc).__name__
        )
        raise HTTPException(503, detail={
            "status": "unavailable",
            "private_storage": "unavailable",
            "reason": type(exc).__name__,
        })


@app.get("/api/health")
def health():
    ffmpeg = shutil.which("ffmpeg")

    return {
        "status": "ok",
        "ffmpeg_available": bool(ffmpeg)
    }




# ---------------- SAFE PROVIDER CAPABILITY STATUS ----------------

@app.get("/api/capabilities")
def provider_capabilities():
    """Expose provider configuration state without exposing credentials."""
    from providers import enrich_capability_status
    rows = [
        item for item in build_provider_registry().status()
        if item["capability"] not in {"transcription", "alignment"}
    ]
    for capability, provider_env, operation in (
        ("transcription", "AI_TRANSCRIPTION_PROVIDER", "transcription"),
        ("alignment", "AI_ALIGNMENT_PROVIDER", "alignment"),
    ):
        provider = os.getenv(provider_env, "elevenlabs").strip().lower() or "elevenlabs"
        credential_present = bool(speech_api_key(operation))
        if provider != "elevenlabs":
            state = "adapter_unavailable"
            message = "No compatible adapter is installed for the selected speech-processing provider."
        elif not credential_present:
            state = "missing_credentials"
            message = "ElevenLabs is selected, but its server-side speech-processing credential is missing."
        else:
            state = "configured_unverified"
            message = "The dedicated ElevenLabs speech workflow is installed. Live health, pricing, private storage, database and worker readiness are still required."
        rows.append({
            "capability": capability,
            "provider": provider,
            "state": state,
            "configured": provider == "elevenlabs",
            "credential_present": credential_present,
            "available": False,
            "message": message,
            "supported_capabilities": [capability] if provider == "elevenlabs" else [],
        })
    rows = enrich_capability_status(rows)
    rows.extend([
        {
            "capability": "local_lyrics_template", "provider": "local",
            "state": "available", "implementation_state": "implemented",
            "configuration_state": "available", "credential_present": False,
            "billing_model": "free_local", "billing_ready": True, "available": True,
            "message": "Built-in English lyrics template generator; no external AI request.",
            "supported_capabilities": ["lyrics_template"],
        },
        {
            "capability": "human_vocal_recording", "provider": "browser",
            "state": "available", "implementation_state": "implemented",
            "configuration_state": "available", "credential_present": False,
            "billing_model": "free_local", "billing_ready": True, "available": True,
            "message": "Real microphone capture through browser MediaRecorder; no synthetic voice.",
            "supported_capabilities": ["microphone_recording"],
        },
        {
            "capability": "local_audio_editing", "provider": "browser",
            "state": "available", "implementation_state": "implemented",
            "configuration_state": "available", "credential_present": False,
            "billing_model": "free_local", "billing_ready": True, "available": True,
            "message": "Browser-based editing and WAV export; advanced mastering features are not included.",
            "supported_capabilities": ["audio_editing", "wav_export"],
        },
        {
            "capability": "local_audio_visualizer", "provider": "browser",
            "state": "available", "implementation_state": "implemented",
            "configuration_state": "available", "credential_present": False,
            "billing_model": "free_local", "billing_ready": True, "available": True,
            "message": "Local waveform-reactive WebM visualizer; not AI audio-to-video.",
            "supported_capabilities": ["audio_visualizer"],
        },
        {
            "capability": "ffmpeg_rendering", "provider": "ffmpeg",
            "state": "available" if shutil.which("ffmpeg") else "dependency_missing",
            "implementation_state": "implemented",
            "configuration_state": "available" if shutil.which("ffmpeg") else "dependency_missing",
            "credential_present": False, "billing_model": "free_local",
            "billing_ready": True, "available": bool(shutil.which("ffmpeg")),
            "message": "Local FFmpeg rendering; advanced timeline effects are not included."
                if shutil.which("ffmpeg") else "FFmpeg executable is missing from the server image.",
            "supported_capabilities": ["mp4_rendering"],
        },
    ])
    return {"capabilities": rows}


# ---------------- FREE LYRICS GENERATOR ----------------

class LyricsRequest(BaseModel):
    theme: str = Field(default="Love and life", max_length=300)
    genre: str = Field(default="Afrobeats", max_length=80)
    language: str = Field(default="English", max_length=40)


@app.post("/api/generate-lyrics")
def generate_lyrics(request: LyricsRequest):

    theme = re.sub(r"\s+", " ", request.theme).strip()
    genre = request.genre.strip()
    language = request.language.strip()

    if not theme:
        theme = "Love and life"

    if language.lower() not in ["english", "en"]:
        raise HTTPException(
            status_code=400,
            detail="The built-in free lyrics generator currently supports English only."
        )

    genre_key = genre.lower()

    if "afro" in genre_key:
        style = "afrobeats"
        chorus_start = "Tonight we rise, let the rhythm take control"
        mood = "dance, celebration and positive energy"

    elif "gospel" in genre_key:
        style = "gospel"
        chorus_start = "I lift my voice, my heart belongs to You"
        mood = "faith, hope and gratitude"

    elif "hip" in genre_key or "rap" in genre_key:
        style = "hip-hop"
        chorus_start = "I came from the bottom, now I'm chasing my dreams"
        mood = "ambition, confidence and determination"

    elif "r&b" in genre_key or "soul" in genre_key:
        style = "R&B"
        chorus_start = "Come a little closer, let me show you how I feel"
        mood = "romance, emotion and connection"

    elif "reggae" in genre_key:
        style = "reggae"
        chorus_start = "Let the good vibes carry us away"
        mood = "peace, freedom and positive energy"

    else:
        style = "pop"
        chorus_start = "We're reaching for the stars tonight"
        mood = "hope, dreams and inspiration"

    title = theme.title()

    lyrics = f"""
TITLE: {title}

GENRE: {genre}

THEME: {theme}

[INTRO]
Oh yeah...
Listen to the story.
This one is for everyone who knows what it means to feel.
Tonight, we bring the feeling alive.

[VERSE 1]
I remember the days when the road wasn't clear,
Carrying my dreams through the doubt and the fear.
Every little moment had a story to tell,
Every time I stumbled, I learned to rise well.
I've been thinking about {theme},
Searching for a reason, trying to find my way.
Through the silent nights and the bright new days,
I keep moving forward, never losing my faith.

[PRE-CHORUS]
And when the world gets heavy,
I won't let my spirit fall.
There's a fire burning inside me,
And I'm ready to give it all.

[CHORUS]
{chorus_start}
{theme.title()}, that's the feeling in my soul.
Let the whole world know, let the good times roll.
{theme.title()}, we're never letting go.
This is our moment, let the whole world know.

[VERSE 2]
Every new beginning starts with a choice,
Every heart has a story, every dream has a voice.
I've seen the rain, I've waited for the sun,
But the journey isn't over, the best is yet to come.
{theme.title()} is the message that I carry,
A little bit of hope that nobody can bury.
Whatever comes tomorrow, I'll be standing tall,
With a heart full of courage, I'll give it my all.

[PRE-CHORUS]
And when the world gets heavy,
I won't let my spirit fall.
There's a fire burning inside me,
And I'm ready to give it all.

[CHORUS]
{chorus_start}
{theme.title()}, that's the feeling in my soul.
Let the whole world know, let the good times roll.
{theme.title()}, we're never letting go.
This is our moment, let the whole world know.

[BRIDGE]
If the road gets rough, I'll keep believing.
If the night gets dark, I'll keep on dreaming.
Every step I take has a meaning.
Every heartbeat tells me I'm still breathing.

[FINAL CHORUS]
{chorus_start}
{theme.title()}, that's the feeling in my soul.
Let the whole world know, let the good times roll.
{theme.title()}, we're never letting go.
This is our moment, let the whole world know.

[OUTRO]
Oh yeah...
This is our story.
This is our time.
{theme.title()}...
Forever in our hearts.
"""

    return {
        "success": True,
        "title": title,
        "genre": genre,
        "language": "English",
        "provider": "local",
        "model": "built-in-free-template",
        "lyrics": lyrics.strip()
    }


# ---------------- VIDEO RENDERING ----------------

@app.post("/api/render-video")
async def render_video(
    request: Request,
    files: list[UploadFile] = File(...),
    user=Depends(get_current_user),
):
    require_csrf(request)
    _rate_limit(request, "ffmpeg-render", limit=3, window=3600)

    if not shutil.which("ffmpeg"):
        raise HTTPException(
            503,
            "FFmpeg is not installed on this server."
        )

    if not files:
        raise HTTPException(
            400,
            "Upload at least one video file."
        )

    if len(files) > 12:
        raise HTTPException(
            413,
            "Maximum 12 clips per render."
        )

    with tempfile.TemporaryDirectory(prefix="rebirth-") as tmp:

        paths = []
        total_upload_size = 0

        for i, upload in enumerate(files):

            suffix = Path(
                upload.filename or "clip.mp4"
            ).suffix.lower()

            if suffix not in {
                ".mp4",
                ".mov",
                ".m4v",
                ".webm",
                ".mkv"
            }:
                raise HTTPException(
                    415,
                    f"Unsupported video type: {suffix}"
                )

            path = Path(tmp) / f"clip_{i:02d}{suffix}"
            size = 0

            try:
                with path.open("wb") as destination:
                    while True:
                        chunk = await upload.read(1024 * 1024)
                        if not chunk:
                            break

                        size += len(chunk)
                        total_upload_size += len(chunk)
                        if total_upload_size > 500 * 1024 * 1024:
                            raise HTTPException(
                                413,
                                "Total upload size must be 500 MB or smaller."
                            )
                        if size > 250 * 1024 * 1024:
                            raise HTTPException(
                                413,
                                "Each clip must be 250 MB or smaller."
                            )

                        destination.write(chunk)
            finally:
                await upload.close()

            paths.append(path)

        output = Path(tmp) / "rebirth-export.mp4"

        normalized = []

        for i, path in enumerate(paths):

            out = Path(tmp) / f"norm_{i:02d}.mp4"

            command = [
                "ffmpeg",
                "-y",
                "-i",
                str(path),
                "-vf",
                "scale=1280:720:force_original_aspect_ratio=decrease,"
                "pad=1280:720:(ow-iw)/2:(oh-ih)/2,"
                "fps=30,format=yuv420p",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-ar",
                "48000",
                "-ac",
                "2",
                str(out)
            ]

            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=600
                )
            except subprocess.TimeoutExpired:
                raise HTTPException(504, "Video normalization exceeded the 10-minute processing limit.")

            if result.returncode:
                raise HTTPException(
                    422,
                    "FFmpeg could not decode a clip: "
                    + result.stderr[-1200:]
                )

            normalized.append(out)

        listing = Path(tmp) / "concat.txt"

        listing.write_text(
            "".join(
                f"file '{path.as_posix()}'\n"
                for path in normalized
            ),
            encoding="utf-8"
        )

        try:
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(listing),
                    "-c",
                    "copy",
                    "-movflags",
                    "+faststart",
                    str(output)
                ],
                capture_output=True,
                text=True,
                timeout=600
            )
        except subprocess.TimeoutExpired:
            raise HTTPException(504, "Video concatenation exceeded the 10-minute processing limit.")

        if result.returncode:
            raise HTTPException(
                422,
                "FFmpeg concat failed: "
                + result.stderr[-1200:]
            )

        persistent = ROOT / "exports"
        persistent.mkdir(exist_ok=True)

        fd, final_name = tempfile.mkstemp(
            prefix="rebirth-video-",
            suffix=".mp4",
            dir=persistent
        )
        os.close(fd)
        final = Path(final_name)
        shutil.copy2(output, final)

    return FileResponse(
        final,
        media_type="video/mp4",
        filename="rebirth-video-export.mp4",
        background=BackgroundTask(final.unlink, missing_ok=True)
    )
