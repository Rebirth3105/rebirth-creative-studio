#!/usr/bin/env python3
"""Local FFmpeg integration smoke test for REBIRTH's multi-clip export profile.

This exercises real FFmpeg/FFprobe binaries without cloud storage, a queue,
provider credentials, or network access. It intentionally mirrors the codec,
scaling, silent-audio, and concat stages used by worker.process_render_job.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path


def run(command: list[str]) -> str:
    result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=90)
    return result.stdout


def main() -> None:
    for binary in ("ffmpeg", "ffprobe"):
        if not shutil.which(binary):
            raise SystemExit(f"Required local binary not found: {binary}")

    with tempfile.TemporaryDirectory(prefix="rebirth-local-render-test-") as directory:
        root = Path(directory)
        sources = [root / "clip-with-audio.mp4", root / "clip-without-audio.mp4"]
        run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc=size=640x360:rate=24:duration=1.2",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.2",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", str(sources[0]),
        ])
        run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=480x270:rate=25:duration=1.2",
            "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(sources[1]),
        ])

        normalized = []
        for index, source in enumerate(sources):
            metadata = json.loads(run([
                "ffprobe", "-v", "error", "-show_entries",
                "format=duration:stream=codec_type,width,height", "-of", "json", str(source),
            ]))
            streams = metadata.get("streams", [])
            if not any(item.get("codec_type") == "video" for item in streams):
                raise AssertionError(f"Source {index} has no video stream")
            has_audio = any(item.get("codec_type") == "audio" for item in streams)
            target = root / f"normalized-{index:02d}.mp4"
            command = [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source),
            ]
            if not has_audio:
                command += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
            command += [
                "-map", "0:v:0", "-map", "0:a:0" if has_audio else "1:a:0",
                "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,fps=30,format=yuv420p",
                "-c:v", "libx264", "-preset", "veryfast", "-threads", "2", "-crf", "23",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
            ]
            if has_audio:
                command += ["-af", "apad"]
            command += ["-shortest", "-movflags", "+faststart", str(target)]
            run(command)
            normalized.append(target)

        concat_list = root / "concat.txt"
        concat_list.write_text(
            "".join(f"file '{path.as_posix()}'\n" for path in normalized),
            encoding="utf-8",
        )
        output = root / "rebirth-local-acceptance.mp4"
        run([
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_list),
            "-c", "copy", "-movflags", "+faststart", str(output),
        ])
        final = json.loads(run([
            "ffprobe", "-v", "error", "-show_entries",
            "format=duration,size:stream=codec_type,codec_name",
            "-of", "json", str(output),
        ]))
        streams = final.get("streams", [])
        codecs = {item.get("codec_type"): item.get("codec_name") for item in streams}
        duration = float((final.get("format") or {}).get("duration", 0))
        if codecs.get("video") != "h264" or codecs.get("audio") != "aac":
            raise AssertionError(f"Unexpected export streams/codecs: {codecs}")
        if not 2.0 <= duration <= 2.6:
            raise AssertionError(f"Unexpected combined export duration: {duration:.3f}s")
        if int((final.get("format") or {}).get("size", 0)) <= 0:
            raise AssertionError("Export file is empty")
        print(
            "PASS: two clips rendered and concatenated; "
            f"H.264/AAC MP4, {duration:.2f}s, {final['format']['size']} bytes"
        )


if __name__ == "__main__":
    main()
