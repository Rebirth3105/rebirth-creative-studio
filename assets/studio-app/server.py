from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
import tempfile, subprocess, shutil, os

ROOT = Path(__file__).parent
app = FastAPI(title="REBIRTH Creative Studio Local Backend")
app.mount('/static', StaticFiles(directory=ROOT/'static'), name='static')

@app.get('/', response_class=HTMLResponse)
def home():
    return (ROOT/'index.html').read_text(encoding='utf-8')

@app.get('/api/health')
def health():
    ffmpeg = shutil.which('ffmpeg')
    return {"status":"ok", "ffmpeg_available": bool(ffmpeg)}

@app.post('/api/render-video')
async def render_video(files: list[UploadFile] = File(...)):
    if not shutil.which('ffmpeg'):
        raise HTTPException(503, 'FFmpeg is not installed on this server.')
    if not files:
        raise HTTPException(400, 'Upload at least one video file.')
    # Conservative cap for this local starter; production hosting needs auth and stricter quotas.
    if len(files) > 12:
        raise HTTPException(413, 'Maximum 12 clips per render.')
    with tempfile.TemporaryDirectory(prefix='rebirth-') as tmp:
        paths=[]
        for i, upload in enumerate(files):
            suffix=Path(upload.filename or 'clip.mp4').suffix.lower()
            if suffix not in {'.mp4','.mov','.m4v','.webm','.mkv'}:
                raise HTTPException(415, f'Unsupported video type: {suffix}')
            data=await upload.read()
            if len(data)>250*1024*1024:
                raise HTTPException(413, 'Each clip must be 250 MB or smaller.')
            p=Path(tmp)/f'clip_{i:02d}{suffix}'
            p.write_bytes(data); paths.append(p)
        output=Path(tmp)/'rebirth-export.mp4'
        # Normalize clips to a consistent 720p landscape sequence and concatenate.
        normalized=[]
        for i,p in enumerate(paths):
            out=Path(tmp)/f'norm_{i:02d}.mp4'
            cmd=['ffmpeg','-y','-i',str(p),'-vf',"scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,fps=30,format=yuv420p",'-c:v','libx264','-preset','veryfast','-crf','23','-c:a','aac','-b:a','128k','-ar','48000','-ac','2',str(out)]
            run=subprocess.run(cmd,capture_output=True,text=True)
            if run.returncode: raise HTTPException(422, 'FFmpeg could not decode a clip: '+run.stderr[-1200:])
            normalized.append(out)
        listing=Path(tmp)/'concat.txt'
        listing.write_text(''.join(f"file '{p.as_posix()}'\n" for p in normalized),encoding='utf-8')
        run=subprocess.run(['ffmpeg','-y','-f','concat','-safe','0','-i',str(listing),'-c','copy','-movflags','+faststart',str(output)],capture_output=True,text=True)
        if run.returncode: raise HTTPException(422,'FFmpeg concat failed: '+run.stderr[-1200:])
        # Copy out of temporary directory before response cleanup.
        persistent=ROOT/'exports'; persistent.mkdir(exist_ok=True)
        final=persistent/'rebirth-video-export.mp4'; shutil.copy2(output,final)
    return FileResponse(final, media_type='video/mp4', filename='rebirth-video-export.mp4', background=None)
