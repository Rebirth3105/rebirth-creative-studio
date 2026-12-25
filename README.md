# REBIRTH CREATIVE STUDIO 2.0

REBIRTH CREATIVE STUDIO is an existing FastAPI/browser creative studio. The current main branch is deployed at https://rebirth-creative-studio.onrender.com/. The production app has not been changed by the feature branch or its draft pull request.

## Existing studio functionality

- Real human microphone capture through browser getUserMedia and MediaRecorder APIs.
- Browser-local audio/video import, preview, basic arrangement, and project JSON backup/import.
- Local deterministic English lyrics template generation; this is not an AI model.
- Browser WAV export for decoded audio buffers, with current limitations.
- Durable FFmpeg MP4 rendering from verified private project assets, queued through Redis/RQ with persisted progress, cancellation, output validation and private MP4 storage. The legacy `/api/render-video` upload endpoint remains synchronous for compatibility; the Video Editor uses the durable job API.

## Feature branch implementation

The draft feature branch adds production-oriented foundations while preserving the existing application:

- Server-side adapters for OpenAI Responses structured lyrics, ElevenLabs Music instrumental/full-song generation, and Runway PixVerse V7 text-to-video.
- Invite-only authentication with Argon2 passwords, revocable HttpOnly sessions, CSRF protection, and a My Projects sign-in panel with project version and provider job history.
- PostgreSQL schema/migration, owner-filtered versioned project-manifest CRUD, local JSON import, and restore-as-new-version.
- Authenticated provider-job estimate/submit/status/cancel APIs with server-side price calculation, explicit cost confirmation, rolling budgets, active-job limits, and idempotency.
- Redis/RQ workers with durable delayed polling for asynchronous provider tasks, private S3-compatible storage, owner-protected generated-asset metadata and short-lived signed downloads.
- Provider research, environment placeholders, architecture documentation, and automated tests.
- Provider-specific, per-asset external-processing consent records with server-side enforcement for future audio-to-video jobs, auditable disclosure versions/hashes, rights confirmation, and revocation.
- A conventional browser-local audio-reactive visualizer that records actual audio playback plus canvas frames to WebM, adds the clip to the Video Editor, and can save it to private object storage. This is explicitly non-AI and does not upload audio to an AI provider.

These are implementation foundations, not production proof. No real provider generation, paid API request, database migration, Render deployment, or persistent media acceptance test has been run.

## Honest capability boundaries

- OpenAI generates structured lyrics; it does not generate music or singing.
- ElevenLabs Music supports instrumental and complete lyric-led song output through the adapter. The returned result is a mixed song, not isolated vocal stems. Singing quality and lyric intelligibility have not been verified with a real provider response.
- Runway PixVerse V7 text-to-video and Gen-4 Turbo image-to-video adapters are implemented with cost estimation, durable job orchestration, and private media handling. No real generated video has been tested in this environment.
- Speech synthesis is not used as a substitute for melodic singing.
- No isolated singing-vocal adapter, native multitrack stems, source separation, speech synthesis, real AI audio-to-video generation, full DSP mixing/mastering, or verified MP3 export is implemented. Image-to-video has a Runway Gen-4 Turbo vertical slice, but live provider acceptance remains pending. Authenticated speech transcription and forced alignment are implemented as durable Redis/RQ tasks with PostgreSQL state, owner-scoped polling, idempotent transcription submissions, private audio storage, and consent revalidation immediately before provider transfer; real-provider acceptance still requires operator credentials and staging infrastructure. The local audio-reactive visualizer is not an AI generation substitute.
- Cloud project manifests persist lyrics and metadata. The feature branch supports authenticated direct-to-private-S3 upload intents, verified completion, per-user storage quota, and signed downloads when a bucket is configured. Private-storage rights confirmation and external-provider consent are separate records. Provider consent is bound to one audio asset, provider, purpose and disclosure version, can be revoked, and is checked server-side before an audio-to-video job estimate/submission. No audio-to-video provider adapter is available yet, so consent alone does not enable generation.
- Lyrics Studio and Video Editor now include cost-confirmed controls for real AI lyrics, instrumental/full-song generation, and Runway text-to-video jobs. They remain unavailable until provider credentials, pricing, database, Redis, and private S3 are configured.
- Asynchronous provider polling and local FFmpeg rendering use durable RQ jobs. FFmpeg source clips must first be uploaded and verified in private project storage (up to 12 clips, 250 MiB each, 500 MiB combined, 10 minutes per clip and 30 minutes total); `/api/jobs/renders` creates a persistent job, `/api/jobs/{id}` reports progress, and the completed MP4 is saved as a private `render` asset. The legacy `/api/render-video` endpoint remains synchronous and is not used by the current Video Editor.

See [ARCHITECTURE.md](ARCHITECTURE.md), [provider research and licensing notes](docs/PROVIDER-RESEARCH.md), [authentication and API configuration](docs/AUTHENTICATION.md), [external media consent and local visualizer](docs/EXTERNAL-MEDIA-CONSENT.md), and [server-side environment placeholders](assets/studio-app/.env.example).

## Run locally

1. Install Python 3.11+ and FFmpeg.
2. Change to `assets/studio-app`.
3. Create and activate a virtual environment.
4. Install dependencies with `pip install -r requirements.txt`.
5. Start with `uvicorn server:app --host 127.0.0.1 --port 8000`.
6. Open `http://127.0.0.1:8000` and allow microphone access.

The existing browser-only workflows can run without PostgreSQL, Redis, or provider keys. Cloud authentication/projects, provider jobs, and persistent generated media require their server-side services.

## Provider and cloud configuration

The feature branch requires PostgreSQL, Redis, a private S3-compatible bucket, and provider credentials before cloud generation, transcription, or alignment can be enabled. Set server-side values from `assets/studio-app/.env.example`; do not place secrets in browser JavaScript or commit credentials.

- Set `DATABASE_URL`, then review and apply the Alembic migration against staging before production.
- Set `AUTH_SECRET_KEY`, `APP_BASE_URL`, `REGISTRATION_INVITE_CODE`, and exact `ALLOWED_ORIGINS` values if cross-origin access is required. Never use wildcard origins with credentialed requests.
- Set `REDIS_URL` and deploy a separate Render Background Worker:
  `rq worker --with-scheduler --url "$REDIS_URL" rebirth-provider-jobs rebirth-transcription-jobs` (the scheduler is required for delayed provider-status polls; the same worker listens for provider generation, transcription/alignment, and FFmpeg render jobs).
- Configure private S3 endpoint, region, bucket, and least-privilege credentials.
- Configure provider-specific API keys, model IDs, and current pricing inputs.
- Set `AI_USER_DAILY_BUDGET_USD`; optional global budget and active-job limit are also available.
- Confirm provider licensing, commercial-use rights, data retention, and attribution requirements for the exact account plan.

Do not enable paid generation until the user sees and confirms the server-calculated estimate. OpenAI and ElevenLabs estimates require operator-supplied pricing rates; Runway uses its documented credit schedule. These are estimates, not guaranteed final vendor charges.

## Tests

From `assets/studio-app/`:

```bash
python -m unittest discover -s tests -v
```

The CI workflow also compiles application modules, validates the Alembic migration in offline PostgreSQL mode, checks browser JavaScript syntax, runs Gitleaks, and runs CodeQL on the pull request. Unit/integration tests use test doubles for external providers; they do not prove genuine provider output.

## Deployment and release status

The feature branch is draft-only and has not been merged or deployed. The existing Render web service is unchanged. The repository has no Render infrastructure manifest. A production rollout requires separate staging validation of PostgreSQL, Redis, S3, the background worker, provider credentials, budget controls, backups, and real media acceptance tests.

Do not describe the platform as production-ready until genuine generated audio/video can be decoded and played, user-owned media survives a restart, per-user access controls are tested against a live database, and the deployed Render service has passed the end-to-end acceptance journeys.
