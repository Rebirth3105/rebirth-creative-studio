# Provider and private-storage acceptance (free-first)

This runbook separates **implementation**, **credential validation**, **billing approval**, and **operational acceptance**. A green implementation check must never imply that a provider is authenticated, affordable, or safe to use.

## Safety boundary

The automated suite must use synthetic fixtures, mocked HTTP responses, a disposable local Redis process, SQLite, and fake S3 clients. It must not:
- call a provider generation endpoint;
- create a provider task or render;
- send a user's media to an external provider;
- set `AI_USER_DAILY_BUDGET_USD` to a positive value;
- deploy to Render, run a production migration, or provision paid infrastructure.

Provider API keys are not needed for CI. Never add credentials to source control, test fixtures, logs, or screenshots.

## Implemented capability map

| Capability | Adapter / execution path | Current acceptance boundary |
|---|---|---|
| Lyrics | OpenAI Responses API adapter | Request schema and response validation tests; live auth/model check requires an operator-approved credential |
| Instrumental | ElevenLabs Music adapter | Request validation tests; live generation is metered and intentionally not exercised |
| Full-song singing | ElevenLabs Music adapter | Composition-plan and explicit singing-direction tests; not an isolated vocal stem |
| Speech synthesis | ElevenLabs TTS path | Request contract tests; speech is not melodic singing |
| Text-to-video | Runway task adapter | Request/cost/host validation tests; task creation is metered and intentionally not exercised |
| Image-to-video | Runway task adapter | Source-image consent and request tests; task creation is metered and intentionally not exercised |
| Transcription / alignment | Dedicated transcription workflow | Timestamp, audio-signature, consent, and pricing-gate tests; do not infer support from the music adapter |
| Singing-vocal stems, separation, enhancement, audio-to-video | No production adapter | Must remain unsupported until a compatible implementation and its own acceptance suite exist |

## Required CI acceptance

Run the repository's existing workflow on the feature branch. It should cover:
1. Provider request construction, schema validation, credential redaction, and fail-closed missing pricing/budget behavior.
2. Provider status truthfulness: credentials alone never mean adapter installed or generation available.
3. Consent scope, ownership, revocation, and provider-source URL expiry/signature behavior.
4. Private-storage key namespace validation, exact upload size, SHA-256 verification, media signatures, server-side encryption request, and signed URL TTL.
5. Worker recovery with a disposable local Redis process and a replacement worker process.
6. FFmpeg local multi-clip render and browser recorder/visualizer checks.

Useful focused test command from `assets/studio-app`:
```bash
python -m unittest discover -s tests -p 'test_*adapter.py' -v
python -m unittest discover -s tests -p 'test_speech_adapter.py' -v
python -m unittest discover -s tests -p 'test_transcription_contract.py' -v
python -m unittest discover -s tests -p 'test_media_consent.py' -v
python -m unittest discover -s tests -p 'test_assets_api.py' -v
python -m unittest discover -s tests -p 'test_storage.py' -v
python -m unittest discover -s tests -p 'test_render_recovery*py' -v
```

## Safe provider credential preflight (no generation)

Only after a credential is deliberately added to a **staging-only** secret store may an operator run the adapter's non-generation health check:
- OpenAI: `GET /v1/models`, then confirm the configured model is listed.
- ElevenLabs: `GET /v1/models`.
- Runway: `GET /v1/organization`.

These are authentication/configuration checks, not proof that generation is enabled, a model is entitled, or a price is acceptable. Do not run them automatically in CI. Never print response headers, API keys, or full provider error bodies. A successful health check must not turn `available` true by itself.

## Private S3-compatible storage acceptance

A real staging bucket is not accepted based only on the presence of environment variables. Before enabling uploads, verify using a dedicated non-production bucket and a disposable synthetic object:
1. The endpoint is HTTPS and credentials are scoped to that bucket only.
2. Bucket/object access is private; anonymous unauthenticated GET and LIST are denied.
3. Server-side encryption is enabled and the upload policy requires the selected encryption mode.
4. Presigned upload policy enforces exact content length, content type, and a short expiry.
5. The application verifies actual bytes, MIME signature, byte count, and SHA-256 before marking an asset READY.
6. Authenticated owner can download; a second user cannot read metadata or obtain a signed URL.
7. Revoked provider consent blocks provider-source access immediately.
8. Object deletion and lifecycle/retention behavior are verified against the storage vendor's actual semantics.

The current unit tests exercise application-side storage policy with fake S3 clients. They do **not** prove a real bucket's public-access configuration, lifecycle policy, credentials, network reachability, or vendor compatibility. Keep storage status blocked until a disposable-bucket integration test passes.

## Explicit release gates

- `configured_unverified`: required server-side credential and model/provider selection exist; only a non-generation health check may be run.
- `pricing_unconfigured`: operator has not supplied a verified current unit rate. Keep generation blocked.
- `paid_generation_disabled`: no explicit positive user budget has been approved. Keep generation blocked.
- `infrastructure_blocked`: durable database, queue, quota, and private storage prerequisites are incomplete.
- `available`: only after health check, pricing and budget gates, infrastructure checks, consent/ownership checks, and a separately approved end-to-end generation acceptance. Do not use this state for unsupported capabilities.

## Current known staging limitations

The staging environment previously audited for this project has no configured `REDIS_URL`, no private S3-compatible storage credentials/bucket, no `MAX_USER_STORAGE_BYTES`, and no positive generation budget. Do not change those settings or trigger a Render deploy as part of this runbook. Re-audit the staging environment before any future activation because configuration may have changed.
