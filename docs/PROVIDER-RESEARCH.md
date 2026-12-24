# Provider research snapshot — 24 December 2026

This is an initial architecture-selection review, not a claim that any provider is connected. Re-check vendor docs, commercial terms, model availability, regional eligibility, retention, and pricing immediately before integration.

## Candidate matrix

| Category | Candidate | Official capability evidence | Constraints / decision |
|---|---|---|---|
| Lyrics / language model | OpenAI Responses API or another server-side LLM API | Responses API is the recommended primitive for new OpenAI integrations. | API billing is separate from ChatGPT plans. Select a model and cost ceiling only after the owner approves a provider budget. |
| Instrumental and full-song generation with vocals | ElevenLabs Eleven Music API | Music v2.5 supports vocal or instrumental output, structured composition plans, multilingual vocals, section editing, and 3-second to 10-minute output. API is paid-plan only. | Strongest documented hosted candidate for one integrated song path. Plan-specific commercial rights apply; API access starts at paid tier. Do not use free-tier output as an application generation service. |
| Stems | ElevenLabs Music Stem Separation API | Separate uploaded audio into two or six stems and return a ZIP. | This is source separation of a completed mix, not native original multitrack generation. Endpoint may have high latency; output format quality depends on plan. |
| Self-hosted music / singing research candidate | ACE-Step v1.5 / ACE-Step 3.5B | Official project describes lyric-conditioned song generation, vocal techniques, 19 languages, and a lyric-to-vocal LoRA; Hugging Face model card states Apache-2.0. | Candidate for a separate GPU worker, not the Render web service. Official model card notes coarse vocal synthesis and limitations; verify exact checkpoint/LoRA availability, inference quality, hardware, and license files before production. |
| Not selected for commercial deployment | Meta MusicGen / AudioCraft | Official repository provides text-to-music and melody-conditioned variants. | Code is MIT but official model weights are CC-BY-NC 4.0. This is not a safe default for a commercial product. Do not deploy the weights for commercial generation without separate rights. |
| Text-to-video / image-to-video | Runway Dev API | Official API exposes asynchronous text-to-video and image-to-video task endpoints, task polling, model routing, and usage estimates. | Pay-as-you-go credits. Pricing varies by model, resolution, duration, and references. Current docs state $0.01 per credit; model-specific rates vary. The request can use dry-run cost estimation. |
| Text-to-video / image-to-video alternative | Luma Dream Machine API | Official docs describe generation requests with IDs and polling; supports text-to-video and image-to-video. | API key and billing account required. New docs point to Luma Agents API; verify current model IDs, output limits, prices, and terms at integration time. |
| Speech synthesis | ElevenLabs TTS API | Separate speech generation API. | Must remain a distinct capability and must never be substituted for singing. |
| Transcription / word alignment | ElevenLabs Speech-to-Text and Forced Alignment | Forced Alignment aligns provided text to audio and returns word/character timestamps. | Alignment is not singing synthesis; validate sung-word accuracy on actual songs before using for lyric videos. |

## Specific documented facts

### ElevenLabs Music
- API quickstart uses the official Python SDK and `ELEVENLABS_API_KEY`; the API is available to paid users only.
- The documented quickstart uses `music_v2_5` and `music_length_ms`.
- Current music docs describe vocal and instrumental generation, section composition plans with lyrics, multilingual vocals, 3 seconds minimum and 10 minutes maximum, and MP3/WAV output.
- Stem separation is a separate multipart endpoint, `POST /v1/music/stem-separation`, with `two_stems_v1` or `six_stems_v1`.
- Terms prohibit prompting for real artist/songwriter names, song titles, album titles, labels, publishers, or distinctive copyrighted lyrics. They also prohibit misleading artist-voice imitation. They restrict music-library distribution and model resale; plan-specific commercial rights and attribution/co-branding obligations must be assessed before offering the service as a platform feature.
- Pricing is plan/usage dependent; no fixed per-minute estimate is recorded here. Require a live estimate and explicit user confirmation before every chargeable job.

### Runway Dev
- Text-to-video is an asynchronous task: submit a request, persist its task ID, then poll task status until succeeded, failed, or cancelled.
- The API requires bearer authentication and a version header; its docs recommend polling at intervals of at least five seconds with jitter and exponential backoff.
- The text-to-video schema and duration/resolution support vary by selected model. Some models allow only short clips; do not promise arbitrary-length one-shot output.
- The billing system uses credits at $0.01 each; per-model rates differ. Use a dry-run estimate when supported, persist the estimate, and ask for explicit cost approval before generation.

### Self-hosting
- The current Render Docker image is a Python 3.11 CPU-oriented web container with FFmpeg. It does not provision a GPU, model weights, PostgreSQL, Redis, object storage, or a worker process.
- Large model inference should run on a separately provisioned GPU worker or a hosted inference API. The existing web service should orchestrate jobs and store metadata only.

## Integration decisions

1. Keep singing and speech as separate capability identifiers and separate adapters.
2. Consider Eleven Music v2.5 for hosted full-song/instrumental generation after paid account, plan rights, terms, cost confirmation, and API credentials are supplied.
3. Consider ACE-Step as a self-hosted GPU-worker candidate; benchmark actual lead vocal intelligibility, lyric adherence, output duration, VRAM, concurrency, and license provenance before production.
4. Do not use MusicGen weights in the commercial production path under their current CC-BY-NC 4.0 model-weight license.
5. Consider Runway Dev for text-to-video and image-to-video after API credentials and a per-user spend cap are approved.
6. Use stem separation only as a labeled post-process; never describe separated stems as native multitrack source stems.
7. Treat audio-to-video synchronization as an internal assembly workflow until an actual provider supports the required input semantics and has been validated with real songs.

## Official sources

- Eleven Music overview and model capabilities: https://elevenlabs.io/docs/overview/capabilities/music
- Eleven Music API quickstart: https://elevenlabs.io/docs/eleven-api/guides/cookbooks/music
- Eleven Music terms and commercial rights: https://elevenlabs.io/music-terms
- ElevenLabs stem separation API: https://elevenlabs.io/docs/api-reference/music/separate-stems
- ElevenLabs forced alignment: https://elevenlabs.io/docs/overview/capabilities/forced-alignment
- ACE-Step official repository: https://github.com/ACE-Music/ACE-Step
- ACE-Step model card: https://huggingface.co/ACE-Music/ACE-Step-v1-3.5B
- Meta AudioCraft / MusicGen model card: https://github.com/facebookresearch/audiocraft/blob/main/model_cards/MUSICGEN_MODEL_CARD.md
- Runway Dev API reference: https://docs.dev.runwayml.com/api/
- Runway Dev pricing: https://docs.dev.runwayml.com/guides/pricing/
- Runway Dev task polling guidance: https://docs.dev.runwayml.com/api-details/sdks/
- Luma API docs: https://docs.lumalabs.ai/docs/welcome
- OpenAI Responses API migration guide: https://developers.openai.com/api/docs/guides/migrate-to-responses
