# REBIRTH CREATIVE STUDIO 2.0

This release updates the creative-production assistant and includes a companion, self-hosted browser studio in `assets/studio-app/`.

## What works in the companion studio
- Real human microphone capture through the browser's `getUserMedia` + `MediaRecorder` APIs. It records the user's microphone; it does not synthesize or replace the voice.
- Import and playback of audio/video files, simple multitrack arrangement, clip positioning, browser audio preview, basic WAV export, and a video preview/timeline.
- Save/load a project manifest and track metadata in browser local storage; download the project JSON and original media separately.
- Optional FastAPI + FFmpeg backend for real MP4 render jobs from uploaded clips.
- Responsive interface for mobile and desktop browsers.

## Honest boundaries
This package is a source bundle, not a hosted cloud studio. The plugin system available for this account supports instruction-based skills but does not provide a Sites-hosted interactive app or a deployed media backend here. To use the studio UI, run the companion app locally or deploy it to hosting you control. Microphone access requires HTTPS or localhost and user permission. Mobile Safari support varies by codec and memory. Browser recording output format is browser-dependent; WAV export is available for decoded audio buffers. Video export requires the optional backend and FFmpeg installed on the server.

AI music generation is not bundled as a functioning model. A real MusicGen/AudioCraft or other compatible model service must be installed separately, with suitable compute and license review. AI video requires a separate compatible video model. No generation controls are presented as working until a model endpoint is configured. Text-to-speech is not singing and is not used for vocal recording.

## Run locally
1. Install Python 3.10+ and FFmpeg.
2. `cd assets/studio-app`
3. `python -m venv .venv && source .venv/bin/activate` (Windows: `.venv\\Scripts\\activate`)
4. `pip install -r requirements.txt`
5. `uvicorn server:app --host 127.0.0.1 --port 8000`
6. Open `http://127.0.0.1:8000` and allow microphone access.

Keep the browser tab open while recording. Use headphones to avoid feedback. For important sessions, save downloaded source recordings and project JSON in more than one location.

## Deploying for phone/computer access
Deploy the FastAPI app behind HTTPS on a server you control. Configure storage limits, authentication, upload validation, retention/deletion policy, rate limits, and a background job queue before exposing it publicly. Do not expose model/API secrets in browser JavaScript.

## Provider architecture foundation

The FastAPI backend exposes `GET /api/capabilities` with safe capability status. Provider contracts and job-state types are in `assets/studio-app/providers.py`. The branch contains real OpenAI Responses lyrics, ElevenLabs Music, and Runway PixVerse V7 adapters. A selected provider or API key is not proof of availability; the backend requires a live health check before worker execution. See [ARCHITECTURE.md](ARCHITECTURE.md), [provider research](docs/PROVIDER-RESEARCH.md), [authentication configuration](docs/AUTHENTICATION.md), and [server-side environment placeholders](assets/studio-app/.env.example).

Run the unit tests from `assets/studio-app/` with:
```bash
python -m unittest discover -s tests -v
```

The repository now includes SQLAlchemy models and an Alembic initial migration for PostgreSQL, an S3-compatible private media-storage service, and Redis/RQ job queue and worker primitives. The storage service does not expose public routes until authenticated ownership checks are in place. To apply it, provision a PostgreSQL database, set `DATABASE_URL` as a server-side secret, then run `cd assets/studio-app && alembic upgrade head`. Authenticated, versioned project-manifest CRUD and local JSON import now use this schema; media asset endpoints are not connected yet. Invite-only authentication endpoints and owner-filtered project-manifest APIs are now present, but provider-job and media-asset ownership APIs are not. There is still no configured database, object-storage bucket, Redis service, or provider credentials. The OpenAI lyrics, ElevenLabs Music, and Runway text-to-video adapters are implemented but cannot be run until provider credentials/credits, cost approval, private S3 storage, and an authenticated job-creation path are configured. Do not expose it as a multi-user cloud project store until ownership checks and those services are implemented.
