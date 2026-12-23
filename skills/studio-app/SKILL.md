---
name: studio-app
description: Use when the user wants to run or troubleshoot the REBIRTH companion web studio for genuine microphone recording, audio/video editing, local project saving, or FFmpeg export.
---

# REBIRTH Studio App — operator guide

The plugin package contains a companion app source at `assets/studio-app/`. It is not hosted by ChatGPT. If asked to record a real voice, guide the user to run or open the companion app on a secure origin, grant microphone permission, select the physical microphone, and use Record/Stop. Do not route voice capture through text-to-speech or synthetic voice. Explain that microphone access is controlled by the browser and user.

## Current working browser features
- Capture microphone audio via MediaRecorder.
- Import audio/video files; create tracks and place clips on a basic timeline.
- Preview imported media; basic audio preview and browser WAV export.
- Save/load project metadata in local browser storage; download project JSON.
- Video preview timeline; optional backend MP4 render using FFmpeg.

## Limits
The app is a starter editor, not a full DAW/NLE. Current browser editing is basic: no professional multitrack automation, pitch correction, advanced transitions, or frame-accurate multi-clip compositing. Video rendering requires the FastAPI backend and FFmpeg. Browser microphone requires HTTPS or localhost. Storage is local to that browser until users download backups; clearing browser data may remove local projects. Original media files should be downloaded/backed up separately.

AI music/video generation is not enabled by default. Only describe a model as connected after the user has configured and tested a compatible endpoint. MusicGen/AudioCraft local inference needs model weights and suitable compute; model licenses must be checked. No TTS voice is used as a substitute for a human performance.

## Troubleshooting
- No microphone: check browser site permission, OS microphone permission, correct input device, HTTPS/localhost, and close other apps holding the mic.
- Recording silent: test microphone input level, reconnect device, and try another supported browser.
- Export failure: check available memory/storage, file codec support, backend logs, and FFmpeg installation.
- Project recovery: import the downloaded `.json` project manifest and re-import the original media files if the browser's local cache was cleared.
