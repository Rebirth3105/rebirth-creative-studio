# Provider research snapshot — 24 December 2026

This is an initial architecture-selection review, not a claim that any provider is connected. Re-check vendor docs, commercial terms, model availability, regional eligibility, retention, and pricing immediately before integration.

## Candidate matrix

| Category | Candidate | Official capability evidence | Constraints / decision |
|---|---|---|---|
| Lyrics / language model | OpenAI Responses API or another server-side LLM API | Responses API is recommended for new OpenAI integrations. | API billing is separate from ChatGPT plans. Select a model and cost ceiling only after owner approval. |
| Instrumental and full-song generation with vocals | ElevenLabs Eleven Music API | Music v2.5 supports vocal or instrumental output, structured composition plans, multilingual vocals, section editing, and 3-second to 10-minute output. API is paid-plan only. | Strong hosted candidate for an integrated song path. Plan-specific commercial rights apply. |
| Stems | ElevenLabs Music Stem Separation API | Separates uploaded audio into two or six stems and returns a ZIP. | Source separation of a completed mix, not native original multitrack generation. May have high latency; output quality depends on plan. |
| Self-hosted music / singing candidate | ACE-Step v1.5 / ACE-Step 3.5B | Official project describes lyric-conditioned generation, vocal techniques, 19 languages, and lyric-to-vocal LoRA; model card identifies Apache-2.0. | Candidate for separate GPU worker, not Render web service. Model card notes coarse vocal synthesis and limitations; verify checkpoint/LoRA, quality, hardware, and license provenance. |
| Not selected for commercial deployment | Meta MusicGen / AudioCraft | Official repository provides text-to-music and melody-conditioned variants. | Code is MIT but model weights are CC-BY-NC 4.0. Not a safe commercial default without separate rights. |
| Text-to-video / image-to-video | Runway Dev API | Official API exposes asynchronous text-to-video/image-to-video tasks, task polling, model routing, and usage estimates. | Pay-as-you-go credits. Pricing varies by model, resolution, duration, and references. Docs state $0.01 per credit; model rates vary. |
| Text-to-video / image-to-video alternative | Luma Dream Machine API | Official docs describe generation requests with IDs and polling; supports text-to-video and image-to-video. | API key and billing required. New docs point to Luma Agents API; verify current model IDs, output limits, prices, and terms. |
| Speech synthesis | ElevenLabs TTS API | Separate speech generation API. | Must remain distinct from singing; never substitute TTS for singing. |
| Transcription / word alignment | ElevenLabs Speech-to-Text and Forced Alignment | Forced Alignment aligns provided text to audio and returns word/character timestamps. | Not singing synthesis; validate sung-word accuracy before lyric-video use. |

## Specific documented facts

### ElevenLabs Music
- Official quickstart uses the Python SDK and `ELEVENLABS_API_KEY`; Music API is available to paid users only.
- Quickstart uses model `music_v2_5` and `music_length_ms`.
- Current docs describe vocal and instrumental generation, section composition plans with lyrics, multilingual vocals, 3-second minimum / 10-minute maximum, and MP3/WAV output.
- Stem separation is a separate multipart endpoint, `POST /v1/music/stem-separation`, with `two_stems_v1` or `six_stems_v1`.
- Terms prohibit prompts using real artist/songwriter names, song/album titles, labels, publishers, or distinctive copyrighted lyrics. They prohibit misleading artist-voice imitation. They restrict music-library distribution and model resale; plan-specific rights and attribution/co-branding obligations must be assessed before platform use.
- Pricing is plan/usage dependent. Require live cost estimation and explicit user confirmation before each chargeable job.

### Runway Dev
- Text-to-video is an asynchronous task: submit, persist task ID, then poll until succeeded, failed, or cancelled.
- API requires bearer authentication and a version header. Docs recommend polling at intervals of at least five seconds with jitter and exponential backoff.
- Duration/resolution support vary by selected model. Do not promise arbitrary-length one-shot output.
- Billing uses credits at $0.01 each; per-model rates differ. Use dry-run estimation where supported and require explicit cost approval.

### Self-hosting
- Current Render Docker image is a Python 3.11 web container with FFmpeg. It does not provision GPU, model weights, PostgreSQL, Redis, object storage, or workers.
- Large model inference should run on a separately provisioned GPU worker or hosted inference API. The web service should orchestrate jobs and store metadata only.

### Runway PixVerse V7
- The branch implements `RunwayTextToVideoAdapter` using the official `POST /v1/text_to_video`, `GET /v1/tasks/{id}`, and `DELETE /v1/tasks/{id}` task lifecycle.
- PixVerse V7 supports 3–60 second text-to-video clips at 480p, 720p, 1080p, and 2K. Native audio can be disabled so the studio can add the user's song later.
- Current Runway Dev pricing is 3.552 credits/sec at 480p, 7.104 at 720p, 14.208 at 1080p, and 26.64 at 2K. Credits cost $0.01 each. A 5-second 720p clip estimates to 36 credits ($0.36). New Runway API projects currently require at least a $10 credit purchase.
- The adapter checks the user's stored cost approval against its local estimate before submitting. It stores the task ID, polls no more frequently than the worker's five-second minimum, uses only provider-reported progress, downloads the completed MP4 from an allowlisted HTTPS host, and stores it in private S3.
- Runway cancellation does not guarantee that running compute stops or that credits are refunded. Image-to-video and audio-to-video are not implemented by this adapter.

### OpenAI Responses API for lyrics
- The branch implements `OpenAIResponsesLyricsAdapter` using `POST /v1/responses` and strict JSON Schema Structured Outputs.
- It requests complete sections (intro, two verses, pre-chorus, chorus, bridge, outro) plus optional harmonies/ad-libs, tempo, key, and production notes. Application validation rejects missing required sections or empty lyrics.
- The model is explicitly configured through `OPENAI_LYRICS_MODEL`; no model ID is hard-coded. API billing is separate from ChatGPT subscriptions. The worker requires a stored cost estimate and approval timestamp before execution.
- The output is saved to the job result and, when a project is attached, a versioned `LyricsRevision`. No real API call has been made because credentials, model selection, and cost approval are not configured.

### Provider job cost confirmation
- The authenticated job API recomputes estimates on the server and requires an exact user-confirmed estimate before enqueueing paid work. It also verifies project ownership, provider selection, adapter capability, provider health, and idempotency.
- Runway uses the published credit schedule in code. OpenAI requires current per-million-token rates via `OPENAI_LYRICS_INPUT_USD_PER_MILLION_TOKENS` and `OPENAI_LYRICS_OUTPUT_USD_PER_MILLION_TOKENS`. ElevenLabs uses an operator-configured effective plan rate via `ELEVENLABS_MUSIC_COST_PER_MINUTE_USD`; this is not represented as a vendor quote. All configurable estimates apply `AI_COST_ESTIMATE_MARGIN`.
- Without required pricing values, estimate requests fail closed. No provider job can be queued without explicit cost confirmation. The job API also enforces a configured rolling 24-hour per-user budget, optional global budget, active-job limit, and request rate limits. Set AI_USER_DAILY_BUDGET_USD, optionally AI_GLOBAL_DAILY_BUDGET_USD, and MAX_ACTIVE_PROVIDER_JOBS_PER_USER. Budget accounting reserves estimates, not verified final vendor charges.


## Licensing, commercial use, and data handling

These notes summarize provider-published terms and are not legal advice. Re-check the actual API agreement, account tier, model-specific terms, and regional rules before enabling customer-facing generation.

- **OpenAI API:** the Services Agreement states that the customer retains rights in inputs and owns outputs (subject to applicable law), and that OpenAI does not use customer content to develop or improve services unless the customer explicitly agrees. Outputs may not be unique. The user must have rights to every input. See the [OpenAI Services Agreement](https://openai.com/policies/services-agreement/).
- **ElevenLabs:** its published guidance says the free plan does not include a commercial license; paid plans generally include one subject to service-specific terms and prohibited-use rules. Eleven Music has separate attribution/plan details, so confirm the exact API account and Music terms before commercial distribution. See [ElevenLabs publishing and commercial-use guidance](https://elevenlabs.io/docs/help-center/legal/can-i-publish-the-content-i-generate-on-the-platform).
- **Runway Dev:** its current terms permit API use in customer applications and do not claim ownership of inputs/outputs, but require “Powered by Runway” attribution/link in applicable end-user interfaces. Standard terms also reserve rights to use inputs/outputs to improve services; Enterprise terms may provide different no-training and retention commitments. The app adds attribution when Runway is selected. See [Runway Terms](https://runway.com/terms-of-use) and [Runway Dev commercial-use guidance](https://dev.runway.com/learn/commercial-use).
- **User rights:** provider permissions do not clear third-party lyrics, samples, compositions, trademarks, images, voices, likenesses, or other source material. The application owner must obtain the necessary user permissions and provide clear disclosures before sending media to an external provider.

## Implemented adapter boundary

The branch now contains `adapters/elevenlabs_music.py` and `adapters/runway_video.py`. ElevenLabs calls the official `POST /v1/music` endpoint, uses `music_v2_5` composition plans for lyric-led full songs, forces instrumental mode for instrumental requests, validates section durations and singing directions, and writes returned audio to private S3. Runway calls the official text-to-video endpoint, persists the asynchronous task ID, polls provider status, and stores completed MP4 output in private S3. The worker refuses provider execution unless an estimated cost and explicit approval timestamp are stored. The ElevenLabs adapter does not support isolated vocal-only generation; that capability remains unavailable. No paid generation request has been sent from this environment because no credentials or cost approval were provided.

## Integration decisions
1. Keep singing and speech as separate capabilities and adapters.
2. Consider Eleven Music v2.5 for hosted full-song/instrumental generation after paid account, plan rights, terms, cost confirmation, and credentials.
3. Consider ACE-Step as a GPU-worker candidate; benchmark vocal intelligibility, lyric adherence, duration, VRAM, concurrency, and license provenance.
4. Do not use MusicGen weights in commercial production under current CC-BY-NC 4.0 model-weight license.
5. Consider Runway Dev for text-to-video/image-to-video after API credentials and per-user spend cap are approved.
6. Use stem separation only as labeled post-processing, never as native multitrack source stems.
7. Treat audio-to-video synchronization as internal assembly until provider semantics and real-song sync are validated.

## Official sources
- Eleven Music overview: https://elevenlabs.io/docs/overview/capabilities/music
- Eleven Music API quickstart: https://elevenlabs.io/docs/eleven-api/guides/cookbooks/music
- Eleven Music terms and rights: https://elevenlabs.io/music-terms
- ElevenLabs stem separation API: https://elevenlabs.io/docs/api-reference/music/separate-stems
- ElevenLabs forced alignment: https://elevenlabs.io/docs/overview/capabilities/forced-alignment
- ACE-Step repository: https://github.com/ACE-Music/ACE-Step
- ACE-Step model card: https://huggingface.co/ACE-Music/ACE-Step-v1-3.5B
- Meta MusicGen model card: https://github.com/facebookresearch/audiocraft/blob/main/model_cards/MUSICGEN_MODEL_CARD.md
- Runway Dev API: https://docs.dev.runwayml.com/api/
- Runway Dev pricing: https://docs.dev.runwayml.com/guides/pricing/
- Runway Dev task polling: https://docs.dev.runwayml.com/api-details/sdks/
- Luma API docs: https://docs.lumalabs.ai/docs/welcome
- OpenAI Responses API guide: https://developers.openai.com/api/docs/guides/migrate-to-responses
