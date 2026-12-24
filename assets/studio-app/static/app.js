const $=id=>document.getElementById(id);

let project={name:'Untitled Project',created:new Date().toISOString(),tracks:[],lyrics:'',songTitle:''};
let takes=[],audioItems=[],videoItems=[],recorder=null,recordChunks=[],recordedBlob=null,recordedUrl=null,timerInt=null,seconds=0,activeAudio=null;
let visualizerContext=null,visualizerSource=null,visualizerAnalyser=null,visualizerFrame=null,visualizerRecorder=null,visualizerChunks=[],visualizerCanvasStream=null,visualizerAudioDestination=null,visualizerLastBlob=null,visualizerLastUrl=null,visualizerRecordedDuration=0;

function nav(view){
    document.querySelectorAll('.view').forEach(x=>x.classList.toggle('active',x.id===view));
    document.querySelectorAll('.nav').forEach(x=>x.classList.toggle('active',x.dataset.view===view));
    if(view==='projects')renderProjectInfo();
    if(view==='video'){renderVisualizerAudioOptions();renderCloudVisualizerAssets();renderConsentAssetOptions();}
}

document.querySelectorAll('.nav').forEach(b=>b.onclick=()=>nav(b.dataset.view));
document.querySelectorAll('[data-go]').forEach(b=>b.onclick=()=>nav(b.dataset.go));

function setStatus(id,msg){
    const el=$(id);
    if(el)el.textContent=msg;
}

function persist(){
    if(!project.cloudManifestOnly){
        project.tracks=[
            ...audioItems.map(x=>({name:x.name,type:'audio',duration:x.duration||0})),
            ...videoItems.map(x=>({name:x.name,type:'video',duration:x.duration||0}))
        ];
    }
    project.lyrics=$('lyricsText').value;
    project.songTitle=$('songTitle').value;
    localStorage.setItem('rebirthStudioProject',JSON.stringify(project));
    setStatus('saveState','Saved locally');
}

function loadLocal(){
    try{
        const p=JSON.parse(localStorage.getItem('rebirthStudioProject'));
        if(p){
            project=p;
            $('lyricsText').value=p.lyrics||'';
            $('songTitle').value=p.songTitle||'';
        }
    }catch(e){}
}

$('newProject').onclick=()=>{
    if(!confirm('Start a new project? Download a backup first if you need this one.'))return;
    project={name:'Untitled Project',created:new Date().toISOString(),tracks:[],lyrics:'',songTitle:''};
    lastGeneratedAudioAssetId=null;
    $('openGeneratedAudioEditor').hidden=true;
    audioItems=[];
    videoItems=[];
    takes=[];
    renderTracks();
    renderVideoTracks();
    $('lyricsText').value='';
    $('songTitle').value='';
    persist();
};

$('saveProject').onclick=persist;
$('saveLyrics').onclick=persist;

function fmt(s){
    s=Math.max(0,Math.floor(s||0));
    return `${String(Math.floor(s/60)).padStart(2,'0')}:${String(s%60).padStart(2,'0')}`;
}

/* LYRICS STUDIO */

if($('makeLyrics')){
    $('makeLyrics').onclick=async()=>{
        const theme=$('lyricTheme').value.trim();
        const genre=$('lyricGenre').value;
        const language=$('lyricLanguage').value;

        if(!theme){
            alert('Please describe the song you want first.');
            return;
        }

        const button=$('makeLyrics');
        const originalText=button.textContent;
        button.disabled=true;
        button.textContent='Generating lyrics...';

        try{
            const response=await fetch('/api/generate-lyrics',{
                method:'POST',
                headers:{'Content-Type':'application/json'},
                body:JSON.stringify({theme,genre,language})
            });

            if(!response.ok){
                let message='Lyrics generation failed.';
                try{
                    const errorData=await response.json();
                    message=errorData.detail||message;
                }catch(e){}
                throw Error(message);
            }

            const data=await response.json();

            if(!data.lyrics){
                throw Error('The server returned an empty lyrics response.');
            }

            $('lyricsText').value=data.lyrics;

            if(data.title){
                $('songTitle').value=data.title;
            }

            persist();
            setStatus('saveState','Lyrics generated and saved locally.');
            alert('Your lyrics have been generated successfully!');

        }catch(error){
            alert('Lyrics generation failed: '+error.message);
        }finally{
            button.disabled=false;
            button.textContent=originalText||'Generate Full Lyrics';
        }
    };
}

/* HUMAN VOCAL RECORDING */

$('recordBtn').onclick=async()=>{
    try{
        if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder){
            throw Error('This browser does not support microphone recording. Try a current Safari or Chrome over HTTPS/localhost.');
        }

        const stream=await navigator.mediaDevices.getUserMedia({
            audio:{
                echoCancellation:false,
                noiseSuppression:false,
                autoGainControl:false
            }
        });

        const mime=[
            'audio/webm;codecs=opus',
            'audio/mp4',
            'audio/webm'
        ].find(t=>MediaRecorder.isTypeSupported(t));

        recorder=new MediaRecorder(stream,mime?{mimeType:mime}:undefined);
        recordChunks=[];

        recorder.ondataavailable=e=>{
            if(e.data.size)recordChunks.push(e.data);
        };

        recorder.onstop=()=>{
            recordedBlob=new Blob(recordChunks,{type:recorder.mimeType||'audio/webm'});
            recordedUrl=URL.createObjectURL(recordedBlob);

            const take={
                name:`Human vocal take ${takes.length+1}`,
                blob:recordedBlob,
                url:recordedUrl,
                type:recordedBlob.type
            };

            takes.push(take);
            renderTakes();
            stream.getTracks().forEach(t=>t.stop());

            $('playTake').disabled=false;
            $('downloadTake').disabled=false;

            setStatus('micStatus','Recording saved in this tab. Download it to keep a permanent copy.');
        };

        recorder.start(250);
        seconds=0;
        $('timer').textContent='00:00';

        timerInt=setInterval(()=>{
            $('timer').textContent=fmt(++seconds);
        },1000);

        $('recordBtn').disabled=true;
        $('stopBtn').disabled=false;
        setStatus('micStatus','Recording from your real microphone…');

    }catch(e){
        setStatus('micStatus',e.message);
    }
};

$('stopBtn').onclick=()=>{
    if(recorder&&recorder.state!=='inactive'){
        recorder.stop();
        clearInterval(timerInt);
    }
    $('recordBtn').disabled=false;
    $('stopBtn').disabled=true;
};

$('playTake').onclick=()=>{
    if(recordedUrl)new Audio(recordedUrl).play();
};

$('downloadTake').onclick=()=>{
    if(recordedBlob){
        downloadBlob(recordedBlob,`rebirth-vocal-${Date.now()}.${recordedBlob.type.includes('mp4')?'m4a':'webm'}`);
    }
};

function renderTakes(){
    const el=$('takes');
    el.className='';
    el.innerHTML='';

    takes.forEach((t,i)=>{
        const row=document.createElement('div');
        row.className='take';

        const label=document.createElement('b');
        label.textContent=t.name;

        const audio=document.createElement('audio');
        audio.controls=true;
        audio.src=t.url;

        const dl=document.createElement('button');
        dl.textContent='Download';
        dl.onclick=()=>downloadBlob(t.blob,`vocal-take-${i+1}.${t.blob.type.includes('mp4')?'m4a':'webm'}`);

        const add=document.createElement('button');
        add.textContent='Add to audio editor';
        add.onclick=()=>{
            project.cloudManifestOnly=false;
            audioItems.push({name:t.name,url:t.url,file:null,blob:t.blob,duration:0});
            renderTracks();
            nav('audio');
        };

        row.append(label,audio,dl,add);
        el.append(row);
    });
}

/* AUDIO EDITOR */

$('audioFiles').onchange=async e=>{
    for(const file of e.target.files){
        const url=URL.createObjectURL(file);
        let duration=0;

        try{
            const a=new Audio(url);
            await new Promise(r=>{
                a.onloadedmetadata=()=>{
                    duration=a.duration;
                    r();
                };
                a.onerror=r;
            });
        }catch{}

        project.cloudManifestOnly=false;
        audioItems.push({name:file.name,url,file,duration});
    }

    renderTracks();
    e.target.value='';
};

function renderTracks(){
    const el=$('audioTracks');
    el.innerHTML='';
    el.className=audioItems.length?'tracks':'tracks empty';
    renderVisualizerAudioOptions();

    if(!audioItems.length){
        el.textContent='Import audio or record a vocal take to begin.';
        return;
    }

    audioItems.forEach((x,i)=>{
        const row=document.createElement('div');
        row.className='track';

        const n=document.createElement('span');
        n.className='track-name';
        n.textContent=x.name;

        const player=document.createElement('audio');
        player.controls=true;
        player.src=x.url;
        player.preload='metadata';

        const meta=document.createElement('small');
        meta.textContent=fmt(x.duration);

        const remove=document.createElement('button');
        remove.textContent='Remove';
        remove.onclick=()=>{
            audioItems.splice(i,1);
            renderTracks();
            persist();
        };

        row.append(n,player,meta,remove);
        el.append(row);
    });

    persist();
}

function renderVisualizerAudioOptions(){
    const select=$('visualizerAudioSource');
    if(!select)return;
    const previous=select.value;
    select.replaceChildren();
    if(!audioItems.length){
        const option=document.createElement('option');option.value='';option.textContent='Import audio in Audio Editor first';select.append(option);setVisualizerAudioSource();return;
    }
    audioItems.forEach((item,index)=>{
        const option=document.createElement('option');option.value=String(index);option.textContent=item.name;select.append(option);
    });
    select.value=audioItems[Number(previous)]?previous:'0';
    setVisualizerAudioSource();
}

function setVisualizerAudioSource(){
    const select=$('visualizerAudioSource'),audio=$('visualizerAudio');
    if(!select||!audio)return;
    const item=audioItems[Number(select.value)];
    if(!item){audio.removeAttribute('src');audio.load();return;}
    if(audio.src!==new URL(item.url,location.href).href){audio.pause();audio.src=item.url;audio.load();}
}

$('visualizerAudioSource').onchange=setVisualizerAudioSource;

function drawAudioVisualizer(){
    const canvas=$('audioVisualizerCanvas');
    if(!canvas||!visualizerAnalyser)return;
    const context=canvas.getContext('2d');
    const width=canvas.width,height=canvas.height;
    const frequencies=new Uint8Array(visualizerAnalyser.frequencyBinCount);
    const waveform=new Uint8Array(visualizerAnalyser.fftSize);
    visualizerAnalyser.getByteFrequencyData(frequencies);
    visualizerAnalyser.getByteTimeDomainData(waveform);
    context.fillStyle='#080811';context.fillRect(0,0,width,height);
    const gradient=context.createLinearGradient(0,0,width,height);
    gradient.addColorStop(0,'#7c3aed');gradient.addColorStop(.55,'#06b6d4');gradient.addColorStop(1,'#ec4899');
    const bars=96,step=Math.max(1,Math.floor(frequencies.length/bars)),barWidth=width/bars*.68;
    for(let i=0;i<bars;i++){
        const value=frequencies[i*step]||0;
        const barHeight=Math.max(3,(value/255)*(height*.58));
        context.fillStyle=gradient;
        context.fillRect(i*(width/bars)+(width/bars-barWidth)/2,(height-barHeight)/2,barWidth,barHeight);
    }
    context.beginPath();context.lineWidth=4;context.strokeStyle='#f8fafc';
    for(let i=0;i<waveform.length;i++){
        const x=i/(waveform.length-1)*width;
        const y=(waveform[i]/255)*height;
        if(i===0)context.moveTo(x,y);else context.lineTo(x,y);
    }
    context.stroke();
    context.fillStyle='#f8fafc';context.font='bold 28px system-ui';context.fillText('REBIRTH · AUDIO REACTIVE',36,54);
    context.fillStyle='#a5b4fc';context.font='18px system-ui';context.fillText('LOCAL VISUALIZER · NOT AI GENERATED',36,height-30);
    visualizerFrame=requestAnimationFrame(drawAudioVisualizer);
}

async function startAudioVisualizer(){
    const status=$('audioVisualizerStatus'),audio=$('visualizerAudio'),canvas=$('audioVisualizerCanvas');
    if(!audioItems.length||!audio.src){status.textContent='Import and select an audio track first.';return;}
    if(!window.MediaRecorder||!canvas.captureStream){status.textContent='This browser does not support canvas video recording.';return;}
    try{
        if(!visualizerContext){
            visualizerContext=new (window.AudioContext||window.webkitAudioContext)();
            visualizerAnalyser=visualizerContext.createAnalyser();visualizerAnalyser.fftSize=2048;
            visualizerSource=visualizerContext.createMediaElementSource(audio);
            // Keep playback audible while giving the recorder a direct, unmodified
            // audio route. The analyser is for visualization only; it must not be
            // the sole path feeding the encoded audio track.
            visualizerSource.connect(visualizerAnalyser);
            visualizerAnalyser.connect(visualizerContext.destination);
        }
        if(visualizerContext.state==='suspended')await visualizerContext.resume();
        if(visualizerRecorder&&visualizerRecorder.state==='recording')throw Error('A visualizer recording is already running.');
        if(audio.ended)audio.currentTime=0;
        visualizerRecordedDuration=0;
        visualizerChunks=[];
        visualizerAudioDestination=visualizerContext.createMediaStreamDestination();
        visualizerSource.connect(visualizerAudioDestination);
        visualizerCanvasStream=canvas.captureStream(30);
        const videoTracks=visualizerCanvasStream.getVideoTracks();
        const audioTracks=visualizerAudioDestination.stream.getAudioTracks();
        if(!videoTracks.length)throw Error('Canvas capture did not provide a video track.');
        if(!audioTracks.length)throw Error('Web Audio did not provide an audio track for the recording.');
        if(audioTracks.some(track=>track.readyState!=='live'||!track.enabled))throw Error('The visualizer audio track is not live and enabled.');
        const stream=new MediaStream([...videoTracks,...audioTracks]);
        const mime=['video/webm;codecs=vp9,opus','video/webm;codecs=vp8,opus','video/webm'].find(type=>MediaRecorder.isTypeSupported(type));
        if(!mime)throw Error('No supported WebM recording format is available in this browser.');
        visualizerRecorder=new MediaRecorder(stream,{mimeType:mime});
        visualizerRecorder.ondataavailable=event=>{if(event.data&&event.data.size)visualizerChunks.push(event.data);};
        visualizerRecorder.onerror=event=>{status.textContent='Visualizer recording error: '+(event.error?.message||'unknown media recorder error');};
        visualizerRecorder.onstart=()=>{
            status.textContent='Recording real-time audio-reactive video locally… Audio track live ('+mime+').';
        };
        visualizerRecorder.onstop=()=>{
            const blob=new Blob(visualizerChunks,{type:'video/webm'});
            if(!blob.size){status.textContent='No video data was recorded.';return;}
            visualizerLastBlob=blob;visualizerLastUrl=URL.createObjectURL(blob);
            const file=new File([blob],'rebirth-audio-visualizer-'+Date.now()+'.webm',{type:'video/webm'});
            videoItems.push({name:file.name,file,url:visualizerLastUrl,duration:visualizerRecordedDuration});
            project.cloudManifestOnly=false;renderVideoTracks();persist();
            $('downloadAudioVisualizer').disabled=false;
            $('saveVisualizerCloud').disabled=false;
            $('downloadAudioVisualizer').onclick=()=>downloadBlob(blob,file.name);
            const preview=$('videoPreview');if(preview)preview.src=visualizerLastUrl;
            status.textContent='Visualizer video recorded as WebM and added to the Video Editor timeline. This is a conventional local visualization, not AI-generated footage.';
            stream.getTracks().forEach(track=>track.stop());
            $('startAudioVisualizer').disabled=false;$('stopAudioVisualizer').disabled=true;
        };
        visualizerRecorder.start(1000);
        $('startAudioVisualizer').disabled=true;$('stopAudioVisualizer').disabled=false;
        status.textContent='Recording real-time audio-reactive video locally…';
        if(visualizerFrame)cancelAnimationFrame(visualizerFrame);
        drawAudioVisualizer();
        await audio.play();
        audio.onended=()=>stopAudioVisualizer();
    }catch(error){
        status.textContent='Could not start visualizer: '+error.message;
        $('startAudioVisualizer').disabled=false;$('stopAudioVisualizer').disabled=true;
        if(visualizerRecorder&&visualizerRecorder.state==='recording')visualizerRecorder.stop();
    }
}

function stopAudioVisualizer(){
    const audio=$('visualizerAudio');
    if(Number.isFinite(audio.currentTime))visualizerRecordedDuration=Math.max(0,audio.currentTime);
    audio.pause();
    if(visualizerFrame){cancelAnimationFrame(visualizerFrame);visualizerFrame=null;}
    if(visualizerRecorder&&visualizerRecorder.state==='recording')visualizerRecorder.stop();
    else{$('startAudioVisualizer').disabled=false;$('stopAudioVisualizer').disabled=true;}
}
$('startAudioVisualizer').onclick=startAudioVisualizer;
$('stopAudioVisualizer').onclick=stopAudioVisualizer;

$('playAll').onclick=()=>{
    if(!audioItems.length)return;
    const x=audioItems[0];

    if(activeAudio){
        activeAudio.pause();
        activeAudio=null;
    }

    activeAudio=new Audio(x.url);
    activeAudio.play();
    setStatus('audioStatus',`Playing ${x.name} (one track preview)`);
};

$('stopAudio').onclick=()=>{
    if(activeAudio)activeAudio.pause();
    setStatus('audioStatus','Stopped');
};

$('exportWav').onclick=async()=>{
    const x=audioItems[0];
    if(!x)return;

    try{
        const ctx=new (window.AudioContext||window.webkitAudioContext)();
        const ab=await (x.blob||x.file).arrayBuffer();
        const decoded=await ctx.decodeAudioData(ab);
        const wav=audioBufferToWav(decoded);

        downloadBlob(new Blob([wav],{type:'audio/wav'}),`${x.name.replace(/\.[^.]+$/,'')}.wav`);
        await ctx.close();
        setStatus('audioStatus','Exported first selected track as WAV.');

    }catch(e){
        setStatus('audioStatus','WAV export failed: '+e.message);
    }
};

function audioBufferToWav(buffer){
    const ch=buffer.numberOfChannels;
    const len=buffer.length*ch*2;
    const out=new ArrayBuffer(44+len);
    const v=new DataView(out);

    const write=(o,s)=>{
        [...s].forEach((c,i)=>v.setUint8(o+i,c.charCodeAt(0)));
    };

    write(0,'RIFF');
    v.setUint32(4,36+len,true);
    write(8,'WAVE');
    write(12,'fmt ');
    v.setUint32(16,16,true);
    v.setUint16(20,1,true);
    v.setUint16(22,ch,true);
    v.setUint32(24,buffer.sampleRate,true);
    v.setUint32(28,buffer.sampleRate*ch*2,true);
    v.setUint16(32,ch*2,true);
    v.setUint16(34,16,true);
    write(36,'data');
    v.setUint32(40,len,true);

    let off=44;

    for(let i=0;i<buffer.length;i++){
        for(let c=0;c<ch;c++){
            let s=Math.max(-1,Math.min(1,buffer.getChannelData(c)[i]));
            v.setInt16(off,s<0?s*32768:s*32767,true);
            off+=2;
        }
    }

    return out;
}

/* VIDEO EDITOR */

$('videoFiles').onchange=async e=>{
    for(const file of e.target.files){
        const url=URL.createObjectURL(file);
        const metaVideo=document.createElement('video');
        metaVideo.preload='metadata';
        metaVideo.src=url;

        const duration=await new Promise(resolve=>{
            metaVideo.onloadedmetadata=()=>resolve(metaVideo.duration||0);
            metaVideo.onerror=()=>resolve(0);
        });

        project.cloudManifestOnly=false;
        videoItems.push({name:file.name,file,url,duration});
    }

    renderVideoTracks();
    e.target.value='';
};

function renderVideoTracks(){
    const el=$('videoTracks');
    el.innerHTML='';
    el.className=videoItems.length?'tracks':'tracks empty';

    if(!videoItems.length){
        el.textContent='Your video clips will appear here.';
        setStatus('videoStatus','No clips imported');
        return;
    }

    videoItems.forEach((x,i)=>{
        const row=document.createElement('div');
        row.className='track timeline-clip';

        const n=document.createElement('span');
        n.className='track-name';
        n.textContent=`${i+1}. ${x.name}`;

        const bar=document.createElement('div');
        bar.className='clip-bar';
        bar.style.width=`${Math.max(18,Math.min(100,(x.duration/Math.max(1,...videoItems.map(v=>v.duration)))*100))}%`;
        bar.textContent=fmt(x.duration);

        const preview=document.createElement('button');
        preview.textContent='Preview';
        preview.onclick=()=>{
            $('videoPreview').src=x.url;
            $('videoPreview').load();
            $('videoPreview').play();
        };

        const up=document.createElement('button');
        up.textContent='↑';
        up.disabled=i===0;
        up.title='Move earlier in sequence';
        up.onclick=()=>{
            [videoItems[i-1],videoItems[i]]=[videoItems[i],videoItems[i-1]];
            renderVideoTracks();
        };

        const down=document.createElement('button');
        down.textContent='↓';
        down.disabled=i===videoItems.length-1;
        down.title='Move later in sequence';
        down.onclick=()=>{
            [videoItems[i+1],videoItems[i]]=[videoItems[i],videoItems[i+1]];
            renderVideoTracks();
        };

        const remove=document.createElement('button');
        remove.textContent='Remove';
        remove.onclick=()=>{
            videoItems.splice(i,1);
            renderVideoTracks();
        };

        row.append(n,bar,preview,up,down,remove);
        el.append(row);
    });

    setStatus('videoStatus',`${videoItems.length} clip(s) in sequence. Use ↑/↓ to reorder before rendering.`);
}

$('renderVideo').onclick=async()=>{
    if(!videoItems.length){
        return setStatus('videoStatus','Import at least one clip.');
    }

    setStatus('videoStatus','Uploading clips to FFmpeg backend…');

    try{
        const fd=new FormData();
        videoItems.forEach(x=>fd.append('files',x.file,x.name));

        const res=await fetch('/api/render-video',{method:'POST',body:fd});
        if(!res.ok)throw Error(await res.text());

        const blob=await res.blob();
        downloadBlob(blob,'rebirth-video-export.mp4');

        setStatus('videoStatus','MP4 rendered by FFmpeg and downloaded.');

    }catch(e){
        setStatus('videoStatus','Render unavailable: '+e.message+'. Ensure FastAPI and FFmpeg are running.');
    }
};

/* DOWNLOAD AND PROJECT MANAGEMENT */

function downloadBlob(blob,name){
    const a=document.createElement('a');
    const url=URL.createObjectURL(blob);

    a.href=url;
    a.download=name;
    document.body.append(a);
    a.click();
    a.remove();

    setTimeout(()=>URL.revokeObjectURL(url),3000);
}

function exportProject(){
    persist();

    const blob=new Blob(
        [JSON.stringify({...project,tracks:project.tracks},null,2)],
        {type:'application/json'}
    );

    downloadBlob(blob,'rebirth-project.json');
}

$('downloadProject').onclick=exportProject;

$('importProject').onchange=async e=>{
    try{
        const p=JSON.parse(await e.target.files[0].text());
        project=p;
        project.cloudManifestOnly=false;
        delete project.cloudId;
        delete project.cloudVersion;
        updateGeneratedAudioButton();

        $('lyricsText').value=p.lyrics||'';
        $('songTitle').value=p.songTitle||'';

        persist();
        renderProjectInfo();
        setStatus('saveState','Project imported');

    }catch(err){
        alert('Invalid project JSON: '+err.message);
    }

    e.target.value='';
};

function renderProjectInfo(){
    const p=JSON.parse(localStorage.getItem('rebirthStudioProject')||'{}');
    $('projectInfo').innerHTML='';

    const d=document.createElement('p');
    d.textContent=`Project: ${p.name||'Untitled'} · Created: ${p.created?new Date(p.created).toLocaleString():'Not saved'} · Audio tracks: ${audioItems.length} · Video clips: ${videoItems.length}`;
    $('projectInfo').append(d);

    const note=document.createElement('p');
    note.textContent='The project JSON stores project metadata and track names, not the media bytes. Download original audio/video files separately.';
    $('projectInfo').append(note);
}

/* LIVE PROVIDER STATUS — no secrets are returned by the backend */

async function loadCapabilities(){
    const container=$('aiCapabilities');
    if(!container)return;
    try{
        const response=await fetch('/api/capabilities',{headers:{'Accept':'application/json'}});
        if(!response.ok)throw Error('Provider status endpoint returned '+response.status);
        const data=await response.json();
        container.innerHTML='';
        for(const item of (data.capabilities||[])){
            const row=document.createElement('div');
            row.className='capability-row';
            const name=document.createElement('span');
            name.textContent=item.capability.replaceAll('_',' ');
            const state=document.createElement('b');
            state.textContent=item.state.replaceAll('_',' ');
            state.title=item.message||'';
            row.append(name,state);
            if(item.provider==='runway'){
                const attribution=document.createElement('a');
                attribution.href='https://runway.com';
                attribution.target='_blank';
                attribution.rel='noopener noreferrer';
                attribution.textContent='Powered by Runway';
                attribution.className='provider-attribution';
                row.append(attribution);
            }
            container.append(row);
        }
        if(!container.children.length)container.textContent='No provider capabilities reported.';
    }catch(error){
        container.textContent='Provider status unavailable: '+error.message;
    }
}

/* RESTORE SAVED PROJECT */

loadLocal();
loadCapabilities();

/* INVITE-ONLY ACCOUNT AND CLOUD PROJECT SYNC */

function readCookie(name){
    const prefix=name+'=';
    const part=document.cookie.split(';').map(x=>x.trim()).find(x=>x.startsWith(prefix));
    return part?decodeURIComponent(part.slice(prefix.length)):'';
}

async function csrfValue(){
    let token=readCookie('rebirth_csrf');
    if(token)return token;
    const response=await fetch('/api/auth/csrf',{credentials:'same-origin'});
    if(!response.ok)throw Error('Could not obtain a CSRF token.');
    const data=await response.json();
    return data.csrf_token||readCookie('rebirth_csrf');
}

async function studioApi(path,options={}){
    const method=(options.method||'GET').toUpperCase();
    const headers={...(options.headers||{})};
    if(method!=='GET'){
        headers['X-CSRF-Token']=await csrfValue();
        if(options.body)headers['Content-Type']='application/json';
    }
    const response=await fetch(path,{...options,method,headers,credentials:'same-origin'});
    const data=await response.json().catch(()=>({}));
    if(!response.ok)throw Error(data.detail||('Request failed ('+response.status+').'));
    return data;
}

async function refreshAccount(){
    const status=$('accountStatus');
    if(!status)return;
    try{
        const user=await studioApi('/api/auth/me');
        status.textContent='Signed in as '+user.email;
        await loadCloudProjects();
        await loadProviderJobs();
    }catch(error){
        status.textContent='Not signed in. Cloud projects require an account.';
        $('cloudProjects').textContent='Sign in to view private cloud projects.';
        $('cloudJobs').textContent='Sign in to view provider jobs.';
    }
}

async function loadCloudProjects(){
    const container=$('cloudProjects');
    if(!container)return;
    try{
        const data=await studioApi('/api/projects');
        container.replaceChildren();
        const projects=data.projects||[];
        if(!projects.length){
            container.textContent='No cloud projects yet. Save the current project to create one.';
            return;
        }
        for(const item of projects){
            const row=document.createElement('div');
            row.className='cloud-project-row';
            const title=document.createElement('span');
            title.textContent=item.title;
            const open=document.createElement('button');
            open.textContent='Open';
            open.onclick=()=>openCloudProject(item.id);
            const history=document.createElement('button');
            history.textContent='History';
            history.onclick=()=>showProjectHistory(item.id,row);
            row.append(title,open,history);
            container.append(row);
        }
    }catch(error){
        container.textContent=error.message;
    }
}


async function showProjectHistory(id,row){
    const existing=row.nextElementSibling;
    if(existing&&existing.classList.contains('project-history')){existing.remove();return;}
    try{
        const data=await studioApi('/api/projects/'+encodeURIComponent(id)+'/versions');
        const panel=document.createElement('div');
        panel.className='project-history';
        const heading=document.createElement('strong');
        heading.textContent='Saved versions';
        panel.append(heading);
        for(const item of (data.versions||[])){
            const line=document.createElement('div');
            line.className='project-history-row';
            const label=document.createElement('span');
            label.textContent='Version '+item.version+(item.created_at?' · '+new Date(item.created_at).toLocaleString():'');
            const restore=document.createElement('button');
            restore.textContent='Restore as latest';
            restore.onclick=async()=>{
                if(!confirm('Restore version '+item.version+'? This creates a new version and keeps all existing history.'))return;
                try{
                    const current=localStorage.getItem('rebirthStudioProject');
                    if(current)localStorage.setItem('rebirthStudioPreviousLocalProject',current);
                    const restored=await studioApi('/api/projects/'+encodeURIComponent(id)+'/restore/'+item.version,{method:'POST'});
                    if(project.cloudId===id){
                        project={...(restored.manifest||{}),cloudId:id,cloudVersion:restored.version,cloudManifestOnly:true};
                        audioItems=[];videoItems=[];takes=[];
                        $('lyricsText').value=project.lyrics||'';
                        $('songTitle').value=project.songTitle||'';
                        renderTracks();renderVideoTracks();
                        localStorage.setItem('rebirthStudioProject',JSON.stringify(project));
                        setStatus('saveState','Restored cloud project version '+item.version);
                    }
                    await loadCloudProjects();
                }catch(error){
                    $('accountStatus').textContent='Version restore failed: '+error.message;
                }
            };
            line.append(label,restore);
            panel.append(line);
        }
        row.after(panel);
    }catch(error){
        $('accountStatus').textContent='Could not load project history: '+error.message;
    }
}

async function openCloudProject(id){
    if(!confirm('Open this cloud project? Your current local project will be backed up in this browser before switching.'))return;
    try{
        const current=localStorage.getItem('rebirthStudioProject');
        if(current)localStorage.setItem('rebirthStudioPreviousLocalProject',current);
        const data=await studioApi('/api/projects/'+encodeURIComponent(id));
        project={...(data.manifest||{}),cloudId:data.id,cloudVersion:data.version,cloudManifestOnly:true};
        updateGeneratedAudioButton();
        audioItems=[];
        videoItems=[];
        takes=[];
        $('lyricsText').value=project.lyrics||'';
        $('songTitle').value=project.songTitle||'';
        renderTracks();
        renderVideoTracks();
        localStorage.setItem('rebirthStudioProject',JSON.stringify(project));
        setStatus('saveState','Cloud manifest loaded; original media remains local');
        renderProjectInfo();
    }catch(error){
        alert('Could not open cloud project: '+error.message);
    }
}

async function saveCloudProject(){
    try{
        persist();
        const manifest=JSON.parse(localStorage.getItem('rebirthStudioProject')||'{}');
        const title=String(project.name||project.songTitle||'Untitled Project').slice(0,240);
        const payload={title,manifest};
        if(project.cloudId)payload.expected_version=project.cloudVersion||1;
        const body=JSON.stringify(payload);
        const path=project.cloudId?('/api/projects/'+encodeURIComponent(project.cloudId)):'/api/projects';
        const data=await studioApi(path,{method:project.cloudId?'PUT':'POST',body});
        project.cloudId=data.id;
        project.cloudVersion=data.version;
        localStorage.setItem('rebirthStudioProject',JSON.stringify(project));
        setStatus('saveState','Saved locally and to private cloud project storage');
        $('accountStatus').textContent='Cloud save complete.';
        await loadCloudProjects();
        await loadProviderJobs();
        return true;
    }catch(error){
        $('accountStatus').textContent='Cloud save failed: '+error.message;
        return false;
    }
}

$('accountRegister').onclick=async()=>{
    try{
        await studioApi('/api/auth/register',{
            method:'POST',
            body:JSON.stringify({
                email:$('accountEmail').value,
                password:$('accountPassword').value,
                invite_code:$('accountInvite').value
            })
        });
        $('accountPassword').value='';
        $('accountInvite').value='';
        await refreshAccount();
    }catch(error){
        $('accountStatus').textContent='Registration failed: '+error.message;
    }
};

$('accountLogin').onclick=async()=>{
    try{
        await studioApi('/api/auth/login',{
            method:'POST',
            body:JSON.stringify({
                email:$('accountEmail').value,
                password:$('accountPassword').value
            })
        });
        $('accountPassword').value='';
        await refreshAccount();
    }catch(error){
        $('accountStatus').textContent='Sign in failed: '+error.message;
    }
};

$('accountLogout').onclick=async()=>{
    try{
        await studioApi('/api/auth/logout',{method:'POST'});
        $('accountStatus').textContent='Signed out.';
        $('cloudProjects').textContent='Sign in to view private cloud projects.';
        $('cloudJobs').textContent='Sign in to view provider jobs.';
    }catch(error){
        $('accountStatus').textContent='Sign out failed: '+error.message;
    }
};

$('saveCloudProject').onclick=saveCloudProject;

$('restoreLocalBackup').onclick=()=>{
    const backup=localStorage.getItem('rebirthStudioPreviousLocalProject');
    if(!backup){
        alert('No previous local manifest backup is available.');
        return;
    }
    if(!confirm('Restore the previous local project manifest? The current workspace manifest will be replaced.'))return;
    try{
        project=JSON.parse(backup);
        project.cloudManifestOnly=true;
        updateGeneratedAudioButton();
        delete project.cloudId;
        delete project.cloudVersion;
        $('lyricsText').value=project.lyrics||'';
        $('songTitle').value=project.songTitle||'';
        audioItems=[];
        videoItems=[];
        takes=[];
        renderTracks();
        renderVideoTracks();
        localStorage.setItem('rebirthStudioProject',JSON.stringify(project));
        setStatus('saveState','Previous local manifest restored; media files remain separate');
        renderProjectInfo();
    }catch(error){
        alert('The saved local backup could not be restored: '+error.message);
    }
};


refreshAccount();

let lastGeneratedAudioAssetId=null;
let activeAILyricsJobId=null;
let activeMusicJobId=null;
let activeTextVideoJobId=null;

async function loadProviderJobs(){
    const container=$('cloudJobs');
    if(!container)return;
    try{
        const data=await studioApi('/api/jobs');
        container.replaceChildren();
        const jobs=data.jobs||[];
        if(!jobs.length){container.textContent='No provider jobs yet.';return;}
        for(const item of jobs){
            const row=document.createElement('div');
            row.className='cloud-project-row';
            const details=document.createElement('span');
            const cost=item.estimated_cost_usd?' · $'+item.estimated_cost_usd:'';
            details.textContent=item.provider+' · '+item.capability+' · '+item.state+cost;
            row.append(details);
            if(item.error_message){
                const error=document.createElement('small');
                error.textContent=item.error_message;
                error.className='job-error';
                row.append(error);
            }
            if(item.result_asset_id){
                const download=document.createElement('button');
                download.textContent='Download asset';
                download.onclick=async()=>{
                    try{
                        const signed=await studioApi('/api/assets/'+encodeURIComponent(item.result_asset_id)+'/download');
                        window.open(signed.url,'_blank','noopener');
                    }catch(error){$('accountStatus').textContent='Asset download failed: '+error.message;}
                };
                row.append(download);
            }
            if(item.state==='QUEUED'||(item.state==='RUNNING'&&item.provider==='runway')){
                const cancel=document.createElement('button');
                cancel.textContent='Cancel';
                cancel.onclick=async()=>{
                    try{
                        await studioApi('/api/jobs/'+encodeURIComponent(item.id)+'/cancel',{method:'POST'});
                        await loadProviderJobs();
                    }catch(error){$('accountStatus').textContent='Job cancellation failed: '+error.message;}
                };
                row.append(cancel);
            }
            container.append(row);
        }
    }catch(error){container.textContent=error.message;}
}
$('refreshCloudJobs').onclick=loadProviderJobs;

function updateGeneratedAudioButton(){
    const assets=(project&&project.generatedAssets)||[];
    lastGeneratedAudioAssetId=assets.filter(x=>x.kind==='generated_audio').map(x=>x.id).pop()||null;
    $('openGeneratedAudioEditor').hidden=!lastGeneratedAudioAssetId;
    const openVisualizer=$('openSavedVisualizer');
    if(openVisualizer)openVisualizer.hidden=!assets.some(x=>x.kind==='audio_visualizer_video'&&x.id);
}
updateGeneratedAudioButton();

async function openGeneratedAudioInEditor(){
    const id=lastGeneratedAudioAssetId||(project.generatedAssets||[]).filter(x=>x.kind==='generated_audio').map(x=>x.id).pop();
    if(!id){alert('No generated audio asset is available in this project.');return;}
    try{
        const signed=await studioApi('/api/assets/'+encodeURIComponent(id)+'/download');
        const response=await fetch(signed.url);
        if(!response.ok)throw Error('Could not retrieve the generated audio asset.');
        const blob=await response.blob();
        const metadataUrl=URL.createObjectURL(blob);
        const duration=await new Promise(resolve=>{
            const audio=new Audio();
            audio.preload='metadata';
            audio.onloadedmetadata=()=>resolve(Number.isFinite(audio.duration)?audio.duration:0);
            audio.onerror=()=>resolve(0);
            audio.src=metadataUrl;
        });
        URL.revokeObjectURL(metadataUrl);
        const extension=(blob.type||'').includes('wav')?'wav':'mp3';
        const file=new File([blob],'generated-song-'+Date.now()+'.'+extension,{type:blob.type||'audio/mpeg'});
        const url=URL.createObjectURL(blob);
        project.cloudManifestOnly=false;
        audioItems.push({name:file.name,url,file,duration});
        renderTracks();
        persist();
        const nav=document.querySelector('.nav[data-view="audio"]');
        if(nav)nav.click();
        setStatus('saveState','Generated audio opened in Audio Editor; original cloud asset remains unchanged');
    }catch(error){$('musicJobStatus').textContent='Could not open generated audio in the editor: '+error.message;}
}
$('openGeneratedAudioEditor').onclick=openGeneratedAudioInEditor;

async function generateAILyrics(){
    const button=$('generateAILyrics'),status=$('aiLyricsStatus');
    button.disabled=true;
    try{
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before AI generation.');
        const request={
            project_id:project.cloudId,provider:'openai',capability:'lyrics',
            payload:{
                idea:$('lyricTheme').value,genre:$('lyricGenre').value,language:$('lyricLanguage').value,
                mood:'uplifting',
                vocal_direction:'melodic sung lead vocal, expressive phrasing, clear intelligible lyrics',
                tempo_bpm:100,key:'artist choice'
            }
        };
        status.textContent='Checking OpenAI provider health and calculating the current estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm('Generate real AI lyrics using '+estimate.provider+'?\nEstimated cost: $'+estimate.estimated_cost_usd+' USD\nModel: '+(estimate.details.model||'configured model')+'\nThis estimate includes the configured safety margin.');
        if(!approved){status.textContent='Cancelled before submission. No provider job was created.';return;}
        const key=(window.crypto&&window.crypto.randomUUID)?window.crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        status.textContent='Submitting the confirmed AI lyrics job…';
        const job=await studioApi('/api/jobs',{method:'POST',body:JSON.stringify({...request,confirm_cost:true,confirmed_cost_usd:estimate.estimated_cost_usd,idempotency_key:key})});
        activeAILyricsJobId=job.id;
        $('cancelAILyrics').disabled=false;
        await loadProviderJobs();
        status.textContent='AI lyrics job '+job.id+' is '+job.state+'. Waiting for provider-reported updates…';
        for(let attempt=0;attempt<1440;attempt++){
            await new Promise(resolve=>setTimeout(resolve,5000));
            const current=await studioApi('/api/jobs/'+encodeURIComponent(job.id));
            status.textContent='AI lyrics job state: '+current.state+'.';
            if(current.state==='COMPLETED'){
                const result=current.result||{};
                if(!result.lyrics)throw Error('Provider job completed without a validated lyrics result.');
                $('lyricsText').value=result.lyrics;
                $('songTitle').value=result.title||$('songTitle').value;
                persist();
                const cloudSaved=await saveCloudProject();
                status.textContent=cloudSaved?'Real AI lyrics generated and saved as a project revision.':'Real AI lyrics generated; local copy remains, but cloud manifest update failed.';
                setStatus('saveState',cloudSaved?'AI lyrics saved to cloud project':'AI lyrics saved locally');
                await loadProviderJobs();
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED')throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){status.textContent='AI lyrics unavailable: '+error.message;}
    finally{activeAILyricsJobId=null;$('cancelAILyrics').disabled=true;button.disabled=false;}
}
$('generateAILyrics').onclick=generateAILyrics;

let activeSpeechAssetUrl=null;
let activeSpeechAssetUrl=null;
async function generateSpeech(){
    const button=$('generateSpeech'),status=$('speechJobStatus');
    const text=String($('speechText').value||'').trim();
    const voiceId=String($('speechVoiceId').value||'').trim();
    if(!text){status.textContent='Enter text before requesting speech synthesis.';return;}
    if(!voiceId){status.textContent='Enter an ElevenLabs voice ID.';return;}
    button.disabled=true;
    $('openSpeechInEditor').hidden=true;
    $('speechDownload').hidden=true;
    try{
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before generating speech.');
        const request={project_id:project.cloudId,provider:'elevenlabs',capability:'speech_synthesis',
            payload:{text,voice_id:voiceId,model_id:$('speechModel').value,output_format:'mp3_44100_128'}};
        status.textContent='Checking ElevenLabs speech API and calculating the configured estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm([
            'Generate real spoken audio with ElevenLabs?',
            'Characters: '+estimate.details.characters,
            'Estimated cost: $'+estimate.estimated_cost_usd+' USD',
            'Model: '+estimate.details.model,
            'This is speech, not singing. The estimate uses your configured plan rate and safety margin.'
        ].join(String.fromCharCode(10)));
        if(!approved){status.textContent='Cancelled before submission. No provider job was created.';return;}
        const key=(window.crypto&&window.crypto.randomUUID)?window.crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        const job=await studioApi('/api/jobs',{method:'POST',body:JSON.stringify({...request,confirm_cost:true,
            confirmed_cost_usd:estimate.estimated_cost_usd,idempotency_key:key})});
        status.textContent='Speech job '+job.id+' is '+job.state+'. Waiting for the worker to save the MP3…';
        for(let attempt=0;attempt<180;attempt++){
            await new Promise(resolve=>setTimeout(resolve,2000));
            const current=await studioApi('/api/jobs/'+encodeURIComponent(job.id));
            status.textContent='Speech job state: '+current.state+'.';
            if(current.state==='COMPLETED'){
                if(!current.result_asset_id)throw Error('Speech job completed without a persisted audio asset.');
                const signed=await studioApi('/api/assets/'+encodeURIComponent(current.result_asset_id)+'/download');
                const response=await fetch(signed.url);
                if(!response.ok)throw Error('The saved speech asset could not be downloaded for preview.');
                const blob=await response.blob();
                if(blob.size<256||!blob.type.includes('audio'))throw Error('The saved speech asset is empty or is not an audio file.');
                if(activeSpeechAssetUrl)URL.revokeObjectURL(activeSpeechAssetUrl);
                activeSpeechAssetUrl=URL.createObjectURL(blob);
                $('speechPreview').src=activeSpeechAssetUrl;
                $('speechDownload').href=activeSpeechAssetUrl;
                $('speechDownload').hidden=false;
                const file=new File([blob],'rebirth-spoken-audio.mp3',{type:'audio/mpeg'});
                const audio=new Audio(activeSpeechAssetUrl);
                const duration=await new Promise(resolve=>{
                    audio.onloadedmetadata=()=>resolve(Number.isFinite(audio.duration)?audio.duration:0);
                    audio.onerror=()=>resolve(0);
                });
                if(duration<=0)throw Error('The generated MP3 could not be decoded by the browser.');
                audioItems.push({name:file.name,url:activeSpeechAssetUrl,file,blob,duration});
                renderTracks();persist();
                $('openSpeechInEditor').hidden=false;
                status.textContent='MP3 retrieved and browser-decoded ('+duration.toFixed(1)+' seconds, '+blob.size+' bytes). Play the preview or open it in Audio Editor.';
                await loadProviderJobs();
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED')throw Error(current.error_message||('Speech job ended with state '+current.state+'.'));
        }
        throw Error('Speech job is still running. Its durable state remains available in provider job history.');
    }catch(error){status.textContent='Speech generation unavailable: '+error.message;}
    finally{button.disabled=false;}
}
$('generateSpeech').onclick=generateSpeech;
$('openSpeechInEditor').onclick=()=>{const nav=document.querySelector('.nav[data-view="audio"]');if(nav)nav.click();};
$('cancelAILyrics').onclick=async()=>{
    if(!activeAILyricsJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeAILyricsJobId)+'/cancel',{method:'POST'});
        $('aiLyricsStatus').textContent='Cancellation state: '+result.state+'.';
        await loadProviderJobs();
    }catch(error){$('aiLyricsStatus').textContent='Cancellation not confirmed: '+error.message;}
};

function buildFullSongCompositionPlan(){
    const lyrics=String($('lyricsText').value||'').trim();
    if(!lyrics)throw Error('Add complete lyrics to the editor before generating a sung full song.');
    const heading=/\[(intro|verse\s*1|pre-chorus|chorus|verse\s*2|bridge|outro)\]/ig;
    const matches=[...lyrics.matchAll(heading)];
    const durationBySection={intro:15000,'verse 1':30000,'pre-chorus':15000,chorus:30000,'verse 2':30000,bridge:30000,outro:15000};
    const styles=[$('lyricGenre').value,'melodic singing','expressive lead vocals','clear intelligible lyrics','natural phrasing'];
    const chunks=[];
    if(!matches.length){
        chunks.push({text:lyrics,duration_ms:120000,positive_styles:styles,negative_styles:['spoken voiceover','speech synthesis']});
    }else{
        for(let index=0;index<matches.length;index++){
            const match=matches[index],start=match.index+match[0].length;
            const end=index+1<matches.length?matches[index+1].index:lyrics.length;
            const sectionText=lyrics.slice(start,end).trim();
            if(!sectionText)continue;
            const section=match[1].toLowerCase().replace(/\s+/g,' ');
            chunks.push({text:sectionText,duration_ms:durationBySection[section]||30000,positive_styles:styles,negative_styles:['spoken voiceover','speech synthesis']});
        }
    }
    if(!chunks.length)throw Error('Lyrics need non-empty sections before full-song generation.');
    return {
        positive_global_styles:[$('lyricGenre').value,'coherent song arrangement','melodic vocal performance'],
        negative_global_styles:['spoken narration','text to speech'],
        chunks
    };
}

async function runMusicGeneration(capability){
    const instrumental=capability==='instrumental';
    const button=$(instrumental?'generateInstrumental':'generateFullSong');
    const other=$(instrumental?'generateFullSong':'generateInstrumental');
    const status=$('musicJobStatus');
    button.disabled=true;other.disabled=true;
    try{
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before music generation.');
        const payload=instrumental
            ?{prompt:String($('instrumentalPrompt').value||'').trim(),music_length_ms:Number($('instrumentalDuration').value),model_id:'music_v2_5'}
            :{composition_plan:buildFullSongCompositionPlan(),model_id:'music_v2_5'};
        if(instrumental&&!payload.prompt)throw Error('Enter an instrumental production prompt first.');
        const request={project_id:project.cloudId,provider:'elevenlabs',capability,payload};
        status.textContent='Checking ElevenLabs Music availability and calculating the configured plan estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm('Generate '+(instrumental?'an instrumental':'a complete mixed song with sung vocals')+'?\nEstimated cost: $'+estimate.estimated_cost_usd+' USD\nDuration: '+estimate.details.duration_seconds+' seconds\nModel: '+estimate.details.model+'\nContinue?');
        if(!approved){status.textContent='Cancelled before submission. No provider job was created.';return;}
        const key=(window.crypto&&window.crypto.randomUUID)?window.crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        const job=await studioApi('/api/jobs',{method:'POST',body:JSON.stringify({...request,confirm_cost:true,confirmed_cost_usd:estimate.estimated_cost_usd,idempotency_key:key})});
        activeMusicJobId=job.id;
        $('cancelMusicJob').disabled=false;
        await loadProviderJobs();
        status.textContent='ElevenLabs Music job '+job.id+' is '+job.state+'. Waiting for provider result…';
        for(let attempt=0;attempt<1440;attempt++){
            await new Promise(resolve=>setTimeout(resolve,5000));
            const current=await studioApi('/api/jobs/'+encodeURIComponent(job.id));
            status.textContent='ElevenLabs Music job state: '+current.state+'.';
            if(current.state==='COMPLETED'){
                if(!current.result_asset_id)throw Error('Provider completed without a persisted audio asset.');
                const download=await studioApi('/api/assets/'+encodeURIComponent(current.result_asset_id)+'/download');
                $('generatedAudioPreview').src=download.url;
                $('generatedAudioPreview').load();
                $('generatedAudioDownload').href=download.url;
                $('generatedAudioDownload').hidden=false;
                $('generatedAudioDownload').textContent='Download generated audio (link expires in five minutes)';
                project.generatedAssets=project.generatedAssets||[];
                project.generatedAssets.push({id:current.result_asset_id,kind:'generated_audio',provider:'elevenlabs',capability});
                updateGeneratedAudioButton();
                persist();
                const cloudSaved=await saveCloudProject();
                status.textContent=instrumental
                    ?(cloudSaved?'Real instrumental audio is ready for playback and download.':'Instrumental generated; local project manifest could not be updated.')
                    :(cloudSaved?'Real full-song audio with sung vocals is ready. This is a mixed song, not separate stems.':'Full song generated; local project manifest could not be updated.');
                await loadProviderJobs();
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED')throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){status.textContent='Music generation unavailable: '+error.message;}
    finally{activeMusicJobId=null;$('cancelMusicJob').disabled=true;button.disabled=false;other.disabled=false;}
}
$('generateInstrumental').onclick=()=>runMusicGeneration('instrumental');
$('generateFullSong').onclick=()=>runMusicGeneration('full_song');
$('cancelMusicJob').onclick=async()=>{
    if(!activeMusicJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeMusicJobId)+'/cancel',{method:'POST'});
        $('musicJobStatus').textContent='Cancellation state: '+result.state+'.';
        await loadProviderJobs();
    }catch(error){$('musicJobStatus').textContent='This provider call may not be interruptible after submission: '+error.message;}
};

async function generateTextVideo(){
    const button=$('generateTextVideo'),status=$('textVideoStatus');
    button.disabled=true;$('generatedVideoDownload').hidden=true;
    try{
        if(!String($('textVideoPrompt').value||'').trim())throw Error('Enter a scene prompt first.');
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before video generation.');
        const request={
            project_id:project.cloudId,provider:'runway',capability:'text_to_video',
            payload:{
                promptText:$('textVideoPrompt').value.trim(),
                duration:Number($('textVideoDuration').value),
                resolution:$('textVideoResolution').value,
                ratio:$('textVideoRatio').value
            }
        };
        status.textContent='Checking Runway availability and calculating the current credit estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm('Generate real Runway video?\nEstimated cost: $'+estimate.estimated_cost_usd+' USD ('+(estimate.details.credits||'')+' credits)\nDuration: '+estimate.details.duration_seconds+' seconds\nResolution: '+estimate.details.resolution+'\nContinue?');
        if(!approved){status.textContent='Cancelled before submission. No provider job was created.';return;}
        const key=(window.crypto&&window.crypto.randomUUID)?window.crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        const job=await studioApi('/api/jobs',{method:'POST',body:JSON.stringify({...request,confirm_cost:true,confirmed_cost_usd:estimate.estimated_cost_usd,idempotency_key:key})});
        activeTextVideoJobId=job.id;
        $('cancelTextVideo').disabled=false;
        await loadProviderJobs();
        status.textContent='Runway job '+job.id+' is '+job.state+'. Waiting for provider-reported task status…';
        for(let attempt=0;attempt<1440;attempt++){
            await new Promise(resolve=>setTimeout(resolve,5000));
            const current=await studioApi('/api/jobs/'+encodeURIComponent(job.id));
            status.textContent='Runway video job state: '+current.state+'.';
            if(current.state==='COMPLETED'){
                if(!current.result_asset_id)throw Error('Video completed without a persisted asset record.');
                const download=await studioApi('/api/assets/'+encodeURIComponent(current.result_asset_id)+'/download');
                $('generatedVideoPreview').src=download.url;
                $('generatedVideoPreview').load();
                $('generatedVideoDownload').href=download.url;
                $('generatedVideoDownload').hidden=false;
                $('generatedVideoDownload').textContent='Download generated MP4 (link expires in five minutes)';
                project.generatedAssets=project.generatedAssets||[];
                project.generatedAssets.push({id:current.result_asset_id,kind:'generated_video',provider:'runway',capability:'text_to_video'});
                persist();
                const cloudSaved=await saveCloudProject();
                status.textContent=cloudSaved?'Runway returned a video asset. Preview and short-lived download link are ready.':'Video generated; local project manifest could not be updated.';
                await loadProviderJobs();
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED')throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){status.textContent='Text-to-video unavailable: '+error.message;}
    finally{activeTextVideoJobId=null;$('cancelTextVideo').disabled=true;button.disabled=false;}
}
$('generateTextVideo').onclick=generateTextVideo;
$('cancelTextVideo').onclick=async()=>{
    if(!activeTextVideoJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeTextVideoJobId)+'/cancel',{method:'POST'});
        $('textVideoStatus').textContent='Cancellation state: '+result.state+'.';
        await loadProviderJobs();
    }catch(error){$('textVideoStatus').textContent='Cancellation not confirmed: '+error.message;}
};


async function openSavedVisualizer(){
    const asset=(project.generatedAssets||[]).filter(x=>x.kind==='audio_visualizer_video'&&x.id).pop();
    if(!asset){$('audioVisualizerStatus').textContent='No saved visualizer video is linked to this project.';return;}
    try{
        const signed=await studioApi('/api/assets/'+encodeURIComponent(asset.id)+'/download');
        const response=await fetch(signed.url);
        if(!response.ok)throw Error('Could not download the saved visualizer asset.');
        const blob=await response.blob();
        const file=new File([blob],asset.fileName||'rebirth-audio-visualizer.webm',{type:blob.type||'video/webm'});
        const url=URL.createObjectURL(blob);
        videoItems.push({name:file.name,file,url,duration:0});
        renderVideoTracks();
        $('videoPreview').src=url;
        $('audioVisualizerStatus').textContent='Saved visualizer reopened from private cloud storage. The original cloud asset remains unchanged.';
    }catch(error){$('audioVisualizerStatus').textContent='Could not reopen saved visualizer: '+error.message;}
}
$('openSavedVisualizer').onclick=openSavedVisualizer;

async function uploadImportedAudioToCloud(){
    const status=$('cloudAudioStatus');
    const button=$('uploadAudioCloud');
    if(!$('cloudAudioRights').checked){
        status.textContent='Confirm that you have rights or permission to store these audio files.';
        return;
    }
    if(!audioItems.length||audioItems.some(item=>!item.file)){
        status.textContent='Import one or more audio files before uploading.';
        return;
    }
    button.disabled=true;
    try{
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before uploading.');
        const uploaded=[];
        for(let index=0;index<audioItems.length;index++){
            const file=audioItems[index].file;
            const extension=String(file.name||'').toLowerCase().split('.').pop();
            const rawMime=file.type||({mp3:'audio/mpeg',wav:'audio/wav',m4a:'audio/mp4',mp4:'audio/mp4',webm:'audio/webm'}[extension]||'');
            const mime=({'audio/mp3':'audio/mpeg','audio/wave':'audio/wav','audio/x-m4a':'audio/mp4'}[rawMime]||rawMime);
            if(!['audio/mpeg','audio/wav','audio/x-wav','audio/mp4','audio/webm'].includes(mime)){
                throw Error('Unsupported audio format for '+file.name+'. Use MP3, WAV, M4A or WebM.');
            }
            status.textContent='Preparing private upload '+(index+1)+' of '+audioItems.length+': '+file.name;
            const intent=await studioApi('/api/assets/upload-intents',{
                method:'POST',
                body:JSON.stringify({
                    project_id:project.cloudId,
                    kind:'source_audio',
                    content_type:mime,
                    size_bytes:file.size,
                    rights_confirmed:true
                })
            });
            const form=new FormData();
            Object.entries(intent.upload.fields||{}).forEach(([key,value])=>form.append(key,value));
            form.append('file',file,file.name);
            const response=await fetch(intent.upload.url,{method:'POST',body:form,credentials:'omit'});
            if(!response.ok)throw Error('Private object upload failed with HTTP '+response.status+'.');
            status.textContent='Verifying uploaded file '+(index+1)+' of '+audioItems.length+'…';
            const verified=await studioApi('/api/assets/'+encodeURIComponent(intent.asset_id)+'/complete',{method:'POST'});
            uploaded.push({
                id:verified.id,
                kind:verified.kind,
                fileName:file.name,
                mimeType:verified.mime_type,
                sizeBytes:verified.size_bytes
            });
        }
        project.sourceAssets=project.sourceAssets||[];
        project.sourceAssets.push(...uploaded);
        renderConsentAssetOptions();
        renderCloudVisualizerAssets();
        persist();
        const cloudSaved=await saveCloudProject();
        status.textContent=cloudSaved
            ?uploaded.length+' source audio file(s) uploaded, verified and linked to the cloud project. They were not sent to an AI provider.'
            :uploaded.length+' source audio file(s) were uploaded and verified; cloud manifest update failed.';
        $('cloudAudioRights').checked=false;
    }catch(error){
        status.textContent='Cloud audio upload failed: '+error.message;
    }finally{button.disabled=false;}
}

$('uploadAudioCloud').onclick=uploadImportedAudioToCloud;

let currentExternalConsentPolicy=null,activeExternalConsentId=null;
function renderConsentAssetOptions(){
    const select=$('consentAudioAsset');if(!select)return;
    const previous=select.value;select.replaceChildren();
    const assets=[
        ...(project.sourceAssets||[]).filter(item=>item.id&&['source_audio','recording','mix','vocal','instrumental','stem'].includes(item.kind)),
        ...(project.generatedAssets||[]).filter(item=>item.id&&['generated_audio','instrumental','mix'].includes(item.kind))
    ];
    if(!assets.length){const option=document.createElement('option');option.value='';option.textContent='Upload audio to private cloud storage first';select.append(option);return;}
    assets.forEach(item=>{const option=document.createElement('option');option.value=item.id;option.textContent=item.fileName||item.name||('Audio asset '+item.id.slice(0,8));select.append(option);});
    select.value=assets.some(item=>item.id===previous)?previous:assets[0].id;
}
$('consentAudioAsset').onchange=()=>{
    currentExternalConsentPolicy=null;activeExternalConsentId=null;
    $('consentPolicyDetails').hidden=true;$('revokeExternalMediaConsent').hidden=true;
    $('grantExternalMediaConsent').disabled=true;
    $('consentStatus').textContent='Review the provider disclosure again for the selected audio asset.';
};
function renderCloudVisualizerAssets(){
    const select=$('cloudVisualizerAudioAsset');if(!select)return;
    const previous=select.value;select.replaceChildren();
    const assets=[
        ...(project.sourceAssets||[]).filter(item=>item.id&&['source_audio','recording','mix','vocal','instrumental','stem'].includes(item.kind)),
        ...(project.generatedAssets||[]).filter(item=>item.id&&['generated_audio','instrumental','mix'].includes(item.kind))
    ];
    if(!assets.length){const option=document.createElement('option');option.value='';option.textContent='No saved audio assets listed';select.append(option);return;}
    assets.forEach(item=>{const option=document.createElement('option');option.value=item.id;option.textContent=item.fileName||item.name||item.kind||('Audio asset '+item.id.slice(0,8));select.append(option);});
    select.value=assets.some(item=>item.id===previous)?previous:assets[0].id;
}
async function openCloudAudioForVisualizer(){
    const id=$('cloudVisualizerAudioAsset').value,status=$('audioVisualizerStatus');
    if(!id){status.textContent='No saved audio asset is available in this cloud project.';return;}
    try{
        const signed=await studioApi('/api/assets/'+encodeURIComponent(id)+'/download');
        const response=await fetch(signed.url);
        if(!response.ok)throw Error('Could not download the selected private audio asset.');
        const blob=await response.blob();
        const extension=(blob.type||signed.mime_type||'audio/mpeg').includes('wav')?'wav':((blob.type||signed.mime_type||'').includes('mp4')?'m4a':'mp3');
        const file=new File([blob],'saved-project-audio-'+Date.now()+'.'+extension,{type:blob.type||signed.mime_type||'audio/mpeg'});
        const url=URL.createObjectURL(blob);
        const duration=await new Promise(resolve=>{
            const probe=new Audio();probe.preload='metadata';
            probe.onloadedmetadata=()=>resolve(Number.isFinite(probe.duration)?probe.duration:0);
            probe.onerror=()=>resolve(0);probe.src=url;
        });
        audioItems.push({name:file.name,url,file,duration});
        renderTracks();
        $('visualizerAudioSource').value=String(audioItems.length-1);
        setVisualizerAudioSource();
        status.textContent='Saved cloud audio loaded into the local visualizer. It was downloaded from your private project storage, not sent to an AI provider.';
    }catch(error){status.textContent='Could not load saved audio: '+error.message;}
}
$('openCloudAudioForVisualizer').onclick=openCloudAudioForVisualizer;

async function loadExternalConsentPolicy(){
    const status=$('consentStatus'),assetId=$('consentAudioAsset').value;
    if(!assetId){status.textContent='Upload and verify an audio file in private cloud storage first.';return;}
    try{
        status.textContent='Loading the currently configured provider disclosure…';
        const data=await studioApi('/api/assets/consent-policies?purpose=audio_to_video');
        const policy=(data.providers||[])[0];
        if(!policy)throw Error(data.message||'No reviewed audio-to-video provider is configured. No external transfer is available.');
        currentExternalConsentPolicy=policy;
        $('consentProviderName').textContent='Provider: '+policy.name+' ('+policy.provider+') · Purpose: '+policy.purpose;
        $('consentReason').textContent='Why this provider receives the file: '+policy.reason;
        $('consentDataShared').replaceChildren();
        (policy.data_shared||[]).forEach(item=>{const li=document.createElement('li');li.textContent=item;$('consentDataShared').append(li);});
        $('consentRetention').textContent=policy.retention;
        $('consentPrivacyLink').href=policy.privacy_url;
        $('consentDisclosureText').textContent=policy.consent_text;
        $('consentPolicyDetails').hidden=false;
        $('consentRightsConfirmed').checked=false;$('consentExternalAuthorized').checked=false;
        $('grantExternalMediaConsent').disabled=false;
        const prior=await studioApi('/api/assets/consents?asset_id='+encodeURIComponent(assetId));
        const active=(prior.consents||[]).find(item=>item.provider===policy.provider&&item.revoked_at===null);
        activeExternalConsentId=active?.id||null;
        $('revokeExternalMediaConsent').hidden=!activeExternalConsentId;
        $('grantExternalMediaConsent').disabled=!!activeExternalConsentId;
        status.textContent=activeExternalConsentId
            ?'Active consent exists for this exact asset/provider/purpose. You may revoke it below.'
            :'No active consent. Review the disclosure and tick both confirmations to authorize external processing.';
    }catch(error){currentExternalConsentPolicy=null;$('consentPolicyDetails').hidden=true;status.textContent='External processing unavailable: '+error.message;}
}
$('loadConsentPolicy').onclick=loadExternalConsentPolicy;
$('grantExternalMediaConsent').onclick=async()=>{
    const policy=currentExternalConsentPolicy,assetId=$('consentAudioAsset').value,status=$('consentStatus');
    if(!policy||!assetId)return;
    if(!$('consentRightsConfirmed').checked||!$('consentExternalAuthorized').checked){status.textContent='Both rights confirmation and explicit provider authorization are required.';return;}
    const button=$('grantExternalMediaConsent');button.disabled=true;
    try{
        const result=await studioApi('/api/assets/consents',{method:'POST',body:JSON.stringify({
            asset_id:assetId,provider:policy.provider,purpose:policy.purpose,
            consent_text_version:policy.consent_text_version,
            rights_confirmed:true,authorize_external_processing:true
        })});
        activeExternalConsentId=result.id;
        $('revokeExternalMediaConsent').hidden=false;
        status.textContent='Consent recorded for '+result.provider+', this exact audio asset and audio-to-video purpose only. No file has been transferred.';
    }catch(error){status.textContent='Consent was not recorded: '+error.message;button.disabled=false;}
};
$('revokeExternalMediaConsent').onclick=async()=>{
    if(!activeExternalConsentId)return;
    try{
        await studioApi('/api/assets/consents/'+encodeURIComponent(activeExternalConsentId)+'/revoke',{method:'POST'});
        activeExternalConsentId=null;$('revokeExternalMediaConsent').hidden=true;
        $('grantExternalMediaConsent').disabled=false;
        $('consentStatus').textContent='Consent revoked. Future submissions for this asset/provider/purpose will be denied.';
    }catch(error){$('consentStatus').textContent='Could not revoke consent: '+error.message;}
};
renderConsentAssetOptions();

$('saveVisualizerCloud').onclick=async()=>{
    const status=$('visualizerCloudStatus'),button=$('saveVisualizerCloud');
    if(!visualizerLastBlob){status.textContent='Record a visualizer video before saving it.';return;}
    if(!$('visualizerCloudRights').checked){status.textContent='Confirm your rights to store this visualizer first.';return;}
    button.disabled=true;
    try{
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud first.');
        const file=new File([visualizerLastBlob],'rebirth-audio-visualizer.webm',{type:'video/webm'});
        const intent=await studioApi('/api/assets/upload-intents',{method:'POST',body:JSON.stringify({
            project_id:project.cloudId,kind:'generated_video',content_type:'video/webm',
            size_bytes:file.size,rights_confirmed:true
        })});
        const form=new FormData();
        Object.entries(intent.upload.fields||{}).forEach(([key,value])=>form.append(key,value));
        form.append('file',file,file.name);
        const response=await fetch(intent.upload.url,{method:'POST',body:form,credentials:'omit'});
        if(!response.ok)throw Error('Private video upload failed with HTTP '+response.status+'.');
        const verified=await studioApi('/api/assets/'+encodeURIComponent(intent.asset_id)+'/complete',{method:'POST'});
        project.generatedAssets=project.generatedAssets||[];
        project.generatedAssets.push({id:verified.id,kind:'audio_visualizer_video',fileName:file.name,mimeType:verified.mime_type,sizeBytes:verified.size_bytes});
        updateGeneratedAudioButton();
        const cloudSaved=await saveCloudProject();
        if(!cloudSaved)throw Error('The video was uploaded and verified, but the project manifest update failed. Its asset ID is '+verified.id+'.');
        status.textContent='Visualizer video uploaded, verified and linked to the private cloud project. It was generated locally and was not sent to an AI provider.';
        $('visualizerCloudRights').checked=false;
    }catch(error){status.textContent='Could not save visualizer to cloud: '+error.message;button.disabled=false;}
};
+estimate.estimated_cost_usd+' USD\nModel: '+estimate.details.model+
            '\nThis is speech, not singing. The estimate uses the configured effective plan rate and safety margin.');
        if(!approved){status.textContent='Cancelled before submission. No provider job was created.';return;}
        const key=(window.crypto&&window.crypto.randomUUID)?window.crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        const job=await studioApi('/api/jobs',{method:'POST',body:JSON.stringify({...request,confirm_cost:true,
            confirmed_cost_usd:estimate.estimated_cost_usd,idempotency_key:key})});
        status.textContent='Speech job '+job.id+' is '+job.state+'. Waiting for the worker to save the MP3…';
        for(let attempt=0;attempt<180;attempt++){
            await new Promise(resolve=>setTimeout(resolve,2000));
            const current=await studioApi('/api/jobs/'+encodeURIComponent(job.id));
            status.textContent='Speech job state: '+current.state+'.';
            if(current.state==='COMPLETED'){
                if(!current.result_asset_id)throw Error('Speech job completed without a persisted audio asset.');
                const signed=await studioApi('/api/assets/'+encodeURIComponent(current.result_asset_id)+'/download');
                const response=await fetch(signed.url);
                if(!response.ok)throw Error('The saved speech asset could not be downloaded for preview.');
                const blob=await response.blob();
                if(blob.size<256||!blob.type.includes('audio'))throw Error('The saved speech asset is empty or is not an audio file.');
                if(activeSpeechAssetUrl)URL.revokeObjectURL(activeSpeechAssetUrl);
                activeSpeechAssetUrl=URL.createObjectURL(blob);
                $('speechPreview').src=activeSpeechAssetUrl;
                $('speechDownload').href=activeSpeechAssetUrl;
                $('speechDownload').hidden=false;
                const file=new File([blob],'rebirth-spoken-audio.mp3',{type:'audio/mpeg'});
                const audio=new Audio(activeSpeechAssetUrl);
                const duration=await new Promise(resolve=>{
                    audio.onloadedmetadata=()=>resolve(Number.isFinite(audio.duration)?audio.duration:0);
                    audio.onerror=()=>resolve(0);
                });
                if(duration<=0)throw Error('The generated MP3 could not be decoded by the browser.');
                audioItems.push({name:file.name,url:activeSpeechAssetUrl,file,blob,duration});
                renderTracks();persist();
                $('openSpeechInEditor').hidden=false;
                status.textContent='Verified MP3 retrieved and decoded ('+duration.toFixed(1)+' seconds, '+blob.size+' bytes). Play the preview or open it in Audio Editor.';
                await loadProviderJobs();
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED')throw Error(current.error_message||('Speech job ended with state '+current.state+'.'));
        }
        throw Error('Speech job is still running. Its durable state remains available in provider job history.');
    }catch(error){status.textContent='Speech generation unavailable: '+error.message;}
    finally{button.disabled=false;}
}
$('generateSpeech').onclick=generateSpeech;
$('openSpeechInEditor').onclick=()=>{const nav=document.querySelector('.nav[data-view="audio"]');if(nav)nav.click();};
$('cancelAILyrics').onclick=async()=>{
    if(!activeAILyricsJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeAILyricsJobId)+'/cancel',{method:'POST'});
        $('aiLyricsStatus').textContent='Cancellation state: '+result.state+'.';
        await loadProviderJobs();
    }catch(error){$('aiLyricsStatus').textContent='Cancellation not confirmed: '+error.message;}
};

function buildFullSongCompositionPlan(){
    const lyrics=String($('lyricsText').value||'').trim();
    if(!lyrics)throw Error('Add complete lyrics to the editor before generating a sung full song.');
    const heading=/\[(intro|verse\s*1|pre-chorus|chorus|verse\s*2|bridge|outro)\]/ig;
    const matches=[...lyrics.matchAll(heading)];
    const durationBySection={intro:15000,'verse 1':30000,'pre-chorus':15000,chorus:30000,'verse 2':30000,bridge:30000,outro:15000};
    const styles=[$('lyricGenre').value,'melodic singing','expressive lead vocals','clear intelligible lyrics','natural phrasing'];
    const chunks=[];
    if(!matches.length){
        chunks.push({text:lyrics,duration_ms:120000,positive_styles:styles,negative_styles:['spoken voiceover','speech synthesis']});
    }else{
        for(let index=0;index<matches.length;index++){
            const match=matches[index],start=match.index+match[0].length;
            const end=index+1<matches.length?matches[index+1].index:lyrics.length;
            const sectionText=lyrics.slice(start,end).trim();
            if(!sectionText)continue;
            const section=match[1].toLowerCase().replace(/\s+/g,' ');
            chunks.push({text:sectionText,duration_ms:durationBySection[section]||30000,positive_styles:styles,negative_styles:['spoken voiceover','speech synthesis']});
        }
    }
    if(!chunks.length)throw Error('Lyrics need non-empty sections before full-song generation.');
    return {
        positive_global_styles:[$('lyricGenre').value,'coherent song arrangement','melodic vocal performance'],
        negative_global_styles:['spoken narration','text to speech'],
        chunks
    };
}

async function runMusicGeneration(capability){
    const instrumental=capability==='instrumental';
    const button=$(instrumental?'generateInstrumental':'generateFullSong');
    const other=$(instrumental?'generateFullSong':'generateInstrumental');
    const status=$('musicJobStatus');
    button.disabled=true;other.disabled=true;
    try{
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before music generation.');
        const payload=instrumental
            ?{prompt:String($('instrumentalPrompt').value||'').trim(),music_length_ms:Number($('instrumentalDuration').value),model_id:'music_v2_5'}
            :{composition_plan:buildFullSongCompositionPlan(),model_id:'music_v2_5'};
        if(instrumental&&!payload.prompt)throw Error('Enter an instrumental production prompt first.');
        const request={project_id:project.cloudId,provider:'elevenlabs',capability,payload};
        status.textContent='Checking ElevenLabs Music availability and calculating the configured plan estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm('Generate '+(instrumental?'an instrumental':'a complete mixed song with sung vocals')+'?\nEstimated cost: $'+estimate.estimated_cost_usd+' USD\nDuration: '+estimate.details.duration_seconds+' seconds\nModel: '+estimate.details.model+'\nContinue?');
        if(!approved){status.textContent='Cancelled before submission. No provider job was created.';return;}
        const key=(window.crypto&&window.crypto.randomUUID)?window.crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        const job=await studioApi('/api/jobs',{method:'POST',body:JSON.stringify({...request,confirm_cost:true,confirmed_cost_usd:estimate.estimated_cost_usd,idempotency_key:key})});
        activeMusicJobId=job.id;
        $('cancelMusicJob').disabled=false;
        await loadProviderJobs();
        status.textContent='ElevenLabs Music job '+job.id+' is '+job.state+'. Waiting for provider result…';
        for(let attempt=0;attempt<1440;attempt++){
            await new Promise(resolve=>setTimeout(resolve,5000));
            const current=await studioApi('/api/jobs/'+encodeURIComponent(job.id));
            status.textContent='ElevenLabs Music job state: '+current.state+'.';
            if(current.state==='COMPLETED'){
                if(!current.result_asset_id)throw Error('Provider completed without a persisted audio asset.');
                const download=await studioApi('/api/assets/'+encodeURIComponent(current.result_asset_id)+'/download');
                $('generatedAudioPreview').src=download.url;
                $('generatedAudioPreview').load();
                $('generatedAudioDownload').href=download.url;
                $('generatedAudioDownload').hidden=false;
                $('generatedAudioDownload').textContent='Download generated audio (link expires in five minutes)';
                project.generatedAssets=project.generatedAssets||[];
                project.generatedAssets.push({id:current.result_asset_id,kind:'generated_audio',provider:'elevenlabs',capability});
                updateGeneratedAudioButton();
                persist();
                const cloudSaved=await saveCloudProject();
                status.textContent=instrumental
                    ?(cloudSaved?'Real instrumental audio is ready for playback and download.':'Instrumental generated; local project manifest could not be updated.')
                    :(cloudSaved?'Real full-song audio with sung vocals is ready. This is a mixed song, not separate stems.':'Full song generated; local project manifest could not be updated.');
                await loadProviderJobs();
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED')throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){status.textContent='Music generation unavailable: '+error.message;}
    finally{activeMusicJobId=null;$('cancelMusicJob').disabled=true;button.disabled=false;other.disabled=false;}
}
$('generateInstrumental').onclick=()=>runMusicGeneration('instrumental');
$('generateFullSong').onclick=()=>runMusicGeneration('full_song');
$('cancelMusicJob').onclick=async()=>{
    if(!activeMusicJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeMusicJobId)+'/cancel',{method:'POST'});
        $('musicJobStatus').textContent='Cancellation state: '+result.state+'.';
        await loadProviderJobs();
    }catch(error){$('musicJobStatus').textContent='This provider call may not be interruptible after submission: '+error.message;}
};

async function generateTextVideo(){
    const button=$('generateTextVideo'),status=$('textVideoStatus');
    button.disabled=true;$('generatedVideoDownload').hidden=true;
    try{
        if(!String($('textVideoPrompt').value||'').trim())throw Error('Enter a scene prompt first.');
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before video generation.');
        const request={
            project_id:project.cloudId,provider:'runway',capability:'text_to_video',
            payload:{
                promptText:$('textVideoPrompt').value.trim(),
                duration:Number($('textVideoDuration').value),
                resolution:$('textVideoResolution').value,
                ratio:$('textVideoRatio').value
            }
        };
        status.textContent='Checking Runway availability and calculating the current credit estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm('Generate real Runway video?\nEstimated cost: $'+estimate.estimated_cost_usd+' USD ('+(estimate.details.credits||'')+' credits)\nDuration: '+estimate.details.duration_seconds+' seconds\nResolution: '+estimate.details.resolution+'\nContinue?');
        if(!approved){status.textContent='Cancelled before submission. No provider job was created.';return;}
        const key=(window.crypto&&window.crypto.randomUUID)?window.crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        const job=await studioApi('/api/jobs',{method:'POST',body:JSON.stringify({...request,confirm_cost:true,confirmed_cost_usd:estimate.estimated_cost_usd,idempotency_key:key})});
        activeTextVideoJobId=job.id;
        $('cancelTextVideo').disabled=false;
        await loadProviderJobs();
        status.textContent='Runway job '+job.id+' is '+job.state+'. Waiting for provider-reported task status…';
        for(let attempt=0;attempt<1440;attempt++){
            await new Promise(resolve=>setTimeout(resolve,5000));
            const current=await studioApi('/api/jobs/'+encodeURIComponent(job.id));
            status.textContent='Runway video job state: '+current.state+'.';
            if(current.state==='COMPLETED'){
                if(!current.result_asset_id)throw Error('Video completed without a persisted asset record.');
                const download=await studioApi('/api/assets/'+encodeURIComponent(current.result_asset_id)+'/download');
                $('generatedVideoPreview').src=download.url;
                $('generatedVideoPreview').load();
                $('generatedVideoDownload').href=download.url;
                $('generatedVideoDownload').hidden=false;
                $('generatedVideoDownload').textContent='Download generated MP4 (link expires in five minutes)';
                project.generatedAssets=project.generatedAssets||[];
                project.generatedAssets.push({id:current.result_asset_id,kind:'generated_video',provider:'runway',capability:'text_to_video'});
                persist();
                const cloudSaved=await saveCloudProject();
                status.textContent=cloudSaved?'Runway returned a video asset. Preview and short-lived download link are ready.':'Video generated; local project manifest could not be updated.';
                await loadProviderJobs();
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED')throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){status.textContent='Text-to-video unavailable: '+error.message;}
    finally{activeTextVideoJobId=null;$('cancelTextVideo').disabled=true;button.disabled=false;}
}
$('generateTextVideo').onclick=generateTextVideo;
$('cancelTextVideo').onclick=async()=>{
    if(!activeTextVideoJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeTextVideoJobId)+'/cancel',{method:'POST'});
        $('textVideoStatus').textContent='Cancellation state: '+result.state+'.';
        await loadProviderJobs();
    }catch(error){$('textVideoStatus').textContent='Cancellation not confirmed: '+error.message;}
};


async function openSavedVisualizer(){
    const asset=(project.generatedAssets||[]).filter(x=>x.kind==='audio_visualizer_video'&&x.id).pop();
    if(!asset){$('audioVisualizerStatus').textContent='No saved visualizer video is linked to this project.';return;}
    try{
        const signed=await studioApi('/api/assets/'+encodeURIComponent(asset.id)+'/download');
        const response=await fetch(signed.url);
        if(!response.ok)throw Error('Could not download the saved visualizer asset.');
        const blob=await response.blob();
        const file=new File([blob],asset.fileName||'rebirth-audio-visualizer.webm',{type:blob.type||'video/webm'});
        const url=URL.createObjectURL(blob);
        videoItems.push({name:file.name,file,url,duration:0});
        renderVideoTracks();
        $('videoPreview').src=url;
        $('audioVisualizerStatus').textContent='Saved visualizer reopened from private cloud storage. The original cloud asset remains unchanged.';
    }catch(error){$('audioVisualizerStatus').textContent='Could not reopen saved visualizer: '+error.message;}
}
$('openSavedVisualizer').onclick=openSavedVisualizer;

async function uploadImportedAudioToCloud(){
    const status=$('cloudAudioStatus');
    const button=$('uploadAudioCloud');
    if(!$('cloudAudioRights').checked){
        status.textContent='Confirm that you have rights or permission to store these audio files.';
        return;
    }
    if(!audioItems.length||audioItems.some(item=>!item.file)){
        status.textContent='Import one or more audio files before uploading.';
        return;
    }
    button.disabled=true;
    try{
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before uploading.');
        const uploaded=[];
        for(let index=0;index<audioItems.length;index++){
            const file=audioItems[index].file;
            const extension=String(file.name||'').toLowerCase().split('.').pop();
            const rawMime=file.type||({mp3:'audio/mpeg',wav:'audio/wav',m4a:'audio/mp4',mp4:'audio/mp4',webm:'audio/webm'}[extension]||'');
            const mime=({'audio/mp3':'audio/mpeg','audio/wave':'audio/wav','audio/x-m4a':'audio/mp4'}[rawMime]||rawMime);
            if(!['audio/mpeg','audio/wav','audio/x-wav','audio/mp4','audio/webm'].includes(mime)){
                throw Error('Unsupported audio format for '+file.name+'. Use MP3, WAV, M4A or WebM.');
            }
            status.textContent='Preparing private upload '+(index+1)+' of '+audioItems.length+': '+file.name;
            const intent=await studioApi('/api/assets/upload-intents',{
                method:'POST',
                body:JSON.stringify({
                    project_id:project.cloudId,
                    kind:'source_audio',
                    content_type:mime,
                    size_bytes:file.size,
                    rights_confirmed:true
                })
            });
            const form=new FormData();
            Object.entries(intent.upload.fields||{}).forEach(([key,value])=>form.append(key,value));
            form.append('file',file,file.name);
            const response=await fetch(intent.upload.url,{method:'POST',body:form,credentials:'omit'});
            if(!response.ok)throw Error('Private object upload failed with HTTP '+response.status+'.');
            status.textContent='Verifying uploaded file '+(index+1)+' of '+audioItems.length+'…';
            const verified=await studioApi('/api/assets/'+encodeURIComponent(intent.asset_id)+'/complete',{method:'POST'});
            uploaded.push({
                id:verified.id,
                kind:verified.kind,
                fileName:file.name,
                mimeType:verified.mime_type,
                sizeBytes:verified.size_bytes
            });
        }
        project.sourceAssets=project.sourceAssets||[];
        project.sourceAssets.push(...uploaded);
        renderConsentAssetOptions();
        renderCloudVisualizerAssets();
        persist();
        const cloudSaved=await saveCloudProject();
        status.textContent=cloudSaved
            ?uploaded.length+' source audio file(s) uploaded, verified and linked to the cloud project. They were not sent to an AI provider.'
            :uploaded.length+' source audio file(s) were uploaded and verified; cloud manifest update failed.';
        $('cloudAudioRights').checked=false;
    }catch(error){
        status.textContent='Cloud audio upload failed: '+error.message;
    }finally{button.disabled=false;}
}

$('uploadAudioCloud').onclick=uploadImportedAudioToCloud;

let currentExternalConsentPolicy=null,activeExternalConsentId=null;
function renderConsentAssetOptions(){
    const select=$('consentAudioAsset');if(!select)return;
    const previous=select.value;select.replaceChildren();
    const assets=[
        ...(project.sourceAssets||[]).filter(item=>item.id&&['source_audio','recording','mix','vocal','instrumental','stem'].includes(item.kind)),
        ...(project.generatedAssets||[]).filter(item=>item.id&&['generated_audio','instrumental','mix'].includes(item.kind))
    ];
    if(!assets.length){const option=document.createElement('option');option.value='';option.textContent='Upload audio to private cloud storage first';select.append(option);return;}
    assets.forEach(item=>{const option=document.createElement('option');option.value=item.id;option.textContent=item.fileName||item.name||('Audio asset '+item.id.slice(0,8));select.append(option);});
    select.value=assets.some(item=>item.id===previous)?previous:assets[0].id;
}
$('consentAudioAsset').onchange=()=>{
    currentExternalConsentPolicy=null;activeExternalConsentId=null;
    $('consentPolicyDetails').hidden=true;$('revokeExternalMediaConsent').hidden=true;
    $('grantExternalMediaConsent').disabled=true;
    $('consentStatus').textContent='Review the provider disclosure again for the selected audio asset.';
};
function renderCloudVisualizerAssets(){
    const select=$('cloudVisualizerAudioAsset');if(!select)return;
    const previous=select.value;select.replaceChildren();
    const assets=[
        ...(project.sourceAssets||[]).filter(item=>item.id&&['source_audio','recording','mix','vocal','instrumental','stem'].includes(item.kind)),
        ...(project.generatedAssets||[]).filter(item=>item.id&&['generated_audio','instrumental','mix'].includes(item.kind))
    ];
    if(!assets.length){const option=document.createElement('option');option.value='';option.textContent='No saved audio assets listed';select.append(option);return;}
    assets.forEach(item=>{const option=document.createElement('option');option.value=item.id;option.textContent=item.fileName||item.name||item.kind||('Audio asset '+item.id.slice(0,8));select.append(option);});
    select.value=assets.some(item=>item.id===previous)?previous:assets[0].id;
}
async function openCloudAudioForVisualizer(){
    const id=$('cloudVisualizerAudioAsset').value,status=$('audioVisualizerStatus');
    if(!id){status.textContent='No saved audio asset is available in this cloud project.';return;}
    try{
        const signed=await studioApi('/api/assets/'+encodeURIComponent(id)+'/download');
        const response=await fetch(signed.url);
        if(!response.ok)throw Error('Could not download the selected private audio asset.');
        const blob=await response.blob();
        const extension=(blob.type||signed.mime_type||'audio/mpeg').includes('wav')?'wav':((blob.type||signed.mime_type||'').includes('mp4')?'m4a':'mp3');
        const file=new File([blob],'saved-project-audio-'+Date.now()+'.'+extension,{type:blob.type||signed.mime_type||'audio/mpeg'});
        const url=URL.createObjectURL(blob);
        const duration=await new Promise(resolve=>{
            const probe=new Audio();probe.preload='metadata';
            probe.onloadedmetadata=()=>resolve(Number.isFinite(probe.duration)?probe.duration:0);
            probe.onerror=()=>resolve(0);probe.src=url;
        });
        audioItems.push({name:file.name,url,file,duration});
        renderTracks();
        $('visualizerAudioSource').value=String(audioItems.length-1);
        setVisualizerAudioSource();
        status.textContent='Saved cloud audio loaded into the local visualizer. It was downloaded from your private project storage, not sent to an AI provider.';
    }catch(error){status.textContent='Could not load saved audio: '+error.message;}
}
$('openCloudAudioForVisualizer').onclick=openCloudAudioForVisualizer;

async function loadExternalConsentPolicy(){
    const status=$('consentStatus'),assetId=$('consentAudioAsset').value;
    if(!assetId){status.textContent='Upload and verify an audio file in private cloud storage first.';return;}
    try{
        status.textContent='Loading the currently configured provider disclosure…';
        const data=await studioApi('/api/assets/consent-policies?purpose=audio_to_video');
        const policy=(data.providers||[])[0];
        if(!policy)throw Error(data.message||'No reviewed audio-to-video provider is configured. No external transfer is available.');
        currentExternalConsentPolicy=policy;
        $('consentProviderName').textContent='Provider: '+policy.name+' ('+policy.provider+') · Purpose: '+policy.purpose;
        $('consentReason').textContent='Why this provider receives the file: '+policy.reason;
        $('consentDataShared').replaceChildren();
        (policy.data_shared||[]).forEach(item=>{const li=document.createElement('li');li.textContent=item;$('consentDataShared').append(li);});
        $('consentRetention').textContent=policy.retention;
        $('consentPrivacyLink').href=policy.privacy_url;
        $('consentDisclosureText').textContent=policy.consent_text;
        $('consentPolicyDetails').hidden=false;
        $('consentRightsConfirmed').checked=false;$('consentExternalAuthorized').checked=false;
        $('grantExternalMediaConsent').disabled=false;
        const prior=await studioApi('/api/assets/consents?asset_id='+encodeURIComponent(assetId));
        const active=(prior.consents||[]).find(item=>item.provider===policy.provider&&item.revoked_at===null);
        activeExternalConsentId=active?.id||null;
        $('revokeExternalMediaConsent').hidden=!activeExternalConsentId;
        $('grantExternalMediaConsent').disabled=!!activeExternalConsentId;
        status.textContent=activeExternalConsentId
            ?'Active consent exists for this exact asset/provider/purpose. You may revoke it below.'
            :'No active consent. Review the disclosure and tick both confirmations to authorize external processing.';
    }catch(error){currentExternalConsentPolicy=null;$('consentPolicyDetails').hidden=true;status.textContent='External processing unavailable: '+error.message;}
}
$('loadConsentPolicy').onclick=loadExternalConsentPolicy;
$('grantExternalMediaConsent').onclick=async()=>{
    const policy=currentExternalConsentPolicy,assetId=$('consentAudioAsset').value,status=$('consentStatus');
    if(!policy||!assetId)return;
    if(!$('consentRightsConfirmed').checked||!$('consentExternalAuthorized').checked){status.textContent='Both rights confirmation and explicit provider authorization are required.';return;}
    const button=$('grantExternalMediaConsent');button.disabled=true;
    try{
        const result=await studioApi('/api/assets/consents',{method:'POST',body:JSON.stringify({
            asset_id:assetId,provider:policy.provider,purpose:policy.purpose,
            consent_text_version:policy.consent_text_version,
            rights_confirmed:true,authorize_external_processing:true
        })});
        activeExternalConsentId=result.id;
        $('revokeExternalMediaConsent').hidden=false;
        status.textContent='Consent recorded for '+result.provider+', this exact audio asset and audio-to-video purpose only. No file has been transferred.';
    }catch(error){status.textContent='Consent was not recorded: '+error.message;button.disabled=false;}
};
$('revokeExternalMediaConsent').onclick=async()=>{
    if(!activeExternalConsentId)return;
    try{
        await studioApi('/api/assets/consents/'+encodeURIComponent(activeExternalConsentId)+'/revoke',{method:'POST'});
        activeExternalConsentId=null;$('revokeExternalMediaConsent').hidden=true;
        $('grantExternalMediaConsent').disabled=false;
        $('consentStatus').textContent='Consent revoked. Future submissions for this asset/provider/purpose will be denied.';
    }catch(error){$('consentStatus').textContent='Could not revoke consent: '+error.message;}
};
renderConsentAssetOptions();

$('saveVisualizerCloud').onclick=async()=>{
    const status=$('visualizerCloudStatus'),button=$('saveVisualizerCloud');
    if(!visualizerLastBlob){status.textContent='Record a visualizer video before saving it.';return;}
    if(!$('visualizerCloudRights').checked){status.textContent='Confirm your rights to store this visualizer first.';return;}
    button.disabled=true;
    try{
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud first.');
        const file=new File([visualizerLastBlob],'rebirth-audio-visualizer.webm',{type:'video/webm'});
        const intent=await studioApi('/api/assets/upload-intents',{method:'POST',body:JSON.stringify({
            project_id:project.cloudId,kind:'generated_video',content_type:'video/webm',
            size_bytes:file.size,rights_confirmed:true
        })});
        const form=new FormData();
        Object.entries(intent.upload.fields||{}).forEach(([key,value])=>form.append(key,value));
        form.append('file',file,file.name);
        const response=await fetch(intent.upload.url,{method:'POST',body:form,credentials:'omit'});
        if(!response.ok)throw Error('Private video upload failed with HTTP '+response.status+'.');
        const verified=await studioApi('/api/assets/'+encodeURIComponent(intent.asset_id)+'/complete',{method:'POST'});
        project.generatedAssets=project.generatedAssets||[];
        project.generatedAssets.push({id:verified.id,kind:'audio_visualizer_video',fileName:file.name,mimeType:verified.mime_type,sizeBytes:verified.size_bytes});
        updateGeneratedAudioButton();
        const cloudSaved=await saveCloudProject();
        if(!cloudSaved)throw Error('The video was uploaded and verified, but the project manifest update failed. Its asset ID is '+verified.id+'.');
        status.textContent='Visualizer video uploaded, verified and linked to the private cloud project. It was generated locally and was not sent to an AI provider.';
        $('visualizerCloudRights').checked=false;
    }catch(error){status.textContent='Could not save visualizer to cloud: '+error.message;button.disabled=false;}
};
