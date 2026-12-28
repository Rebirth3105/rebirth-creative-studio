const $=id=>document.getElementById(id);

let project={name:'Untitled Project',created:new Date().toISOString(),tracks:[],lyrics:'',songTitle:'',masterGainDb:0,masterLimiterEnabled:true,masterLimiterCeilingDb:-1};
let takes=[],audioItems=[],videoItems=[],recorder=null,recordChunks=[],recordedBlob=null,recordedUrl=null,timerInt=null,seconds=0,activeAudio=null;
let projectAudioContext=null,projectMasterBus=null,projectPlayback={playing:false,startedAt:0,offset:0,frame:0};
let visualizerContext=null,visualizerSource=null,visualizerAnalyser=null,visualizerFrame=null,visualizerRecorder=null,visualizerChunks=[],visualizerCanvasStream=null,visualizerAudioDestination=null,visualizerLastBlob=null,visualizerLastUrl=null,visualizerRecordedDuration=0;

function nav(view){
    document.querySelectorAll('.view').forEach(x=>x.classList.toggle('active',x.id===view));
    document.querySelectorAll('.nav').forEach(x=>x.classList.toggle('active',x.dataset.view===view));
    if(view==='projects')renderProjectInfo();
    if(view==='video'){renderVisualizerAudioOptions();renderCloudVisualizerAssets();renderConsentAssetOptions();renderImageSourceOptions();}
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
            ...audioItems.map(x=>({name:x.name,type:'audio',duration:x.duration||0,sourceDuration:x.sourceDuration||x.duration||0,trimStart:x.trimStart||0,trimEnd:x.trimEnd??(x.sourceDuration||x.duration||0),fadeIn:x.fadeIn||0,fadeOut:x.fadeOut||0,bass:x.bass||0,mid:x.mid||0,treble:x.treble||0,compressor:!!x.compressor,reverb:x.reverb||0,delay:x.delay||0,startOffset:x.startOffset||0,gain:x.gain??1,pan:x.pan||0,muted:!!x.muted,solo:!!x.solo,role:x.role||'other',automation:Array.isArray(x.automation)?x.automation:[]})),
            ...videoItems.map(x=>({name:x.name,type:'video',duration:x.duration||0}))
        ];
    }
    project.masterGainDb=Number.isFinite(Number(project.masterGainDb))?Math.max(-12,Math.min(6,Number(project.masterGainDb))):0;project.masterLimiterEnabled=project.masterLimiterEnabled!==false;project.masterLimiterCeilingDb=Number.isFinite(Number(project.masterLimiterCeilingDb))?Math.max(-6,Math.min(-1,Number(project.masterLimiterCeilingDb))):-1;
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
            syncMasterControls();
        }
    }catch(e){}
}

$('newProject').onclick=()=>{
    if(!confirm('Start a new project? Download a backup first if you need this one.'))return;
    project={name:'Untitled Project',created:new Date().toISOString(),tracks:[],lyrics:'',songTitle:'',masterGainDb:0,masterLimiterEnabled:true,masterLimiterCeilingDb:-1};
    syncMasterControls();
    lastGeneratedAudioAssetId=null;
    $('openGeneratedAudioEditor').hidden=true;
    audioItems=[];
    videoItems=[];
    takes.forEach(t=>{if(t.url)URL.revokeObjectURL(t.url);});
    if(recordedUrl)URL.revokeObjectURL(recordedUrl);
    recordedUrl=null;
    recordedBlob=null;
    if(takePlayback){takePlayback.pause();takePlayback=null;}
    takes=[];
    renderTakes();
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
let recordingStream=null;
let takePlayback=null;

async function refreshMicrophoneInputs(){
    const select=$('microphoneInput');
    if(!select||!navigator.mediaDevices?.enumerateDevices)return;
    try{
        const devices=await navigator.mediaDevices.enumerateDevices();
        const inputs=devices.filter(device=>device.kind==='audioinput');
        const selected=select.value;
        select.innerHTML='';
        const fallback=document.createElement('option');
        fallback.value='';
        fallback.textContent='Default microphone';
        select.append(fallback);
        inputs.forEach((device,index)=>{
            const option=document.createElement('option');
            option.value=device.deviceId;
            option.textContent=device.label||`Microphone ${index+1}`;
            select.append(option);
        });
        if(inputs.some(device=>device.deviceId===selected))select.value=selected;
    }catch(error){
        setStatus('micStatus','Microphone list unavailable. The default input can still be used.');
    }
}

if(navigator.mediaDevices?.addEventListener){
    navigator.mediaDevices.addEventListener('devicechange',refreshMicrophoneInputs);
}
refreshMicrophoneInputs();

$('recordBtn').onclick=async()=>{
    const button=$('recordBtn');
    button.disabled=true;
    try{
        if(!window.isSecureContext){
            throw Error('Microphone access requires a secure HTTPS page. Open the REBIRTH staging link directly in your browser.');
        }
        if(!navigator.mediaDevices?.getUserMedia){
            throw Error('This browser or embedded preview does not expose microphone access. Open the studio directly in Chrome or Safari.');
        }
        if(!window.MediaRecorder){
            throw Error('This browser does not support MediaRecorder. Update Chrome or Safari to record audio.');
        }
        const deviceId=$('microphoneInput')?.value;
        const audio=deviceId?{deviceId:{exact:deviceId},echoCancellation:false,noiseSuppression:false,autoGainControl:false}:{echoCancellation:false,noiseSuppression:false,autoGainControl:false};
        recordingStream=await navigator.mediaDevices.getUserMedia({audio});
        await refreshMicrophoneInputs();

        const mimeCandidates=['audio/webm;codecs=opus','audio/mp4;codecs=mp4a.40.2','audio/mp4','audio/webm'];
        const mime=mimeCandidates.find(type=>MediaRecorder.isTypeSupported?.(type));
        recorder=new MediaRecorder(recordingStream,mime?{mimeType:mime}:undefined);
        recordChunks=[];
        recordedBlob=null;
        if(takePlayback){takePlayback.pause();takePlayback.currentTime=0;takePlayback=null;}
        $('playTake').disabled=true;
        $('downloadTake').disabled=true;

        recorder.ondataavailable=event=>{
            if(event.data?.size)recordChunks.push(event.data);
        };
        recorder.onerror=event=>{
            setStatus('micStatus',event.error?.message||'The browser reported a recording error.');
            if(recorder&&recorder.state!=='inactive')recorder.stop();
        };
        recorder.onstop=()=>{
            clearInterval(timerInt);
            recordedBlob=new Blob(recordChunks,{type:recorder?.mimeType||recordChunks[0]?.type||'application/octet-stream'});
            if(!recordedBlob.size){
                setStatus('micStatus','No audio data was captured. Check microphone permission and input selection, then try again.');
            }else{
                recordedUrl=URL.createObjectURL(recordedBlob);
                const take={name:`Human vocal take ${takes.length+1}`,blob:recordedBlob,url:recordedUrl,type:recordedBlob.type};
                takes.push(take);
                renderTakes();
                $('playTake').disabled=false;
                $('downloadTake').disabled=false;
                setStatus('micStatus',`Recording captured successfully (${(recordedBlob.size/1024).toFixed(1)} KB). Download it or add it to Audio Editor.`);
            }
            recordingStream?.getTracks().forEach(track=>track.stop());
            recordingStream=null;
            $('recordBtn').disabled=false;
            $('pauseRecordBtn').disabled=true;
            $('pauseRecordBtn').textContent='Ⅱ Pause';
            $('stopBtn').disabled=true;
        };

        recorder.start(250);
        seconds=0;
        $('timer').textContent='00:00';
        timerInt=setInterval(()=>{$('timer').textContent=fmt(++seconds);},1000);
        $('stopBtn').disabled=false;
        $('pauseRecordBtn').disabled=false;
        setStatus('micStatus','Recording from your real microphone. Speak or sing now; press Pause or Stop when finished.');
    }catch(error){
        recordingStream?.getTracks().forEach(track=>track.stop());
        recordingStream=null;
        button.disabled=false;
        let message=error?.message||'Microphone recording could not start.';
        if(error?.name==='NotAllowedError'||error?.name==='PermissionDeniedError')message='Microphone permission was denied. Allow microphone access for this site in your browser settings, then reload.';
        if(error?.name==='NotFoundError'||error?.name==='DevicesNotFoundError')message='No microphone was found. Connect or enable a microphone and try again.';
        if(error?.name==='NotReadableError'||error?.name==='TrackStartError')message='The microphone is busy or unavailable. Close other apps using it and try again.';
        if(error?.name==='OverconstrainedError')message='The selected microphone is unavailable. Choose Default microphone and try again.';
        setStatus('micStatus',message);
    }
};

$('pauseRecordBtn').onclick=()=>{
    if(!recorder)return;
    if(recorder.state==='recording'){
        recorder.pause();
        clearInterval(timerInt);
        $('pauseRecordBtn').textContent='▶ Resume';
        setStatus('micStatus','Recording paused. Resume when ready, or stop to save this take.');
    }else if(recorder.state==='paused'){
        recorder.resume();
        $('pauseRecordBtn').textContent='Ⅱ Pause';
        timerInt=setInterval(()=>{$('timer').textContent=fmt(++seconds);},1000);
        setStatus('micStatus','Recording resumed from your microphone.');
    }
};

$('stopBtn').onclick=()=>{
    if(recorder&&recorder.state!=='inactive')recorder.stop();
};

$('playTake').onclick=async()=>{
    if(!recordedUrl)return;
    try{
        if(takePlayback){takePlayback.pause();takePlayback.currentTime=0;}
        takePlayback=new Audio(recordedUrl);
        await takePlayback.play();
    }catch(error){setStatus('micStatus','Playback could not start. Use the audio player beside the saved take.');}
};

$('downloadTake').onclick=()=>{
    if(recordedBlob){
        const ext=recordedBlob.type.includes('mp4')?'m4a':recordedBlob.type.includes('webm')?'webm':'audio';
        downloadBlob(recordedBlob,`rebirth-vocal-${Date.now()}.${ext}`);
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
        audio.preload='metadata';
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
        audio.load();
    });
}

/* SPEECH TRANSCRIPTION AND FORCED ALIGNMENT */
let activeTranscript=null,transcriptionRequestKey=null,alignmentRequestKey=null;
function renderTranscriptWords(words){
    const host=$('transcriptWords');host.replaceChildren();host.className=words.length?'tracks':'tracks empty';
    if(!words.length){host.textContent='No word timing data returned.';return;}
    words.filter(w=>w.type==='word'||!w.type).forEach((word,index)=>{
        const row=document.createElement('div');row.className='track-row';
        const seek=document.createElement('button');seek.type='button';seek.className='textbtn transcript-word transcript-word-seek';seek.textContent=word.text;
        seek.dataset.start=String(Number(word.start)||0);seek.dataset.end=String(Number(word.end)||0);
        seek.title='Word '+(index+1)+' at '+Number(word.start).toFixed(3)+' seconds';
        seek.onclick=()=>seekProjectTime(Number(word.start)||0);
        const time=document.createElement('small');time.textContent=Number(word.start).toFixed(3)+'s – '+Number(word.end).toFixed(3)+'s';
        row.append(seek,time);host.append(row);
    });
    updateActiveTranscriptWord(projectPlayback.offset);
}
function updateActiveTranscriptWord(time){
    document.querySelectorAll('.transcript-word-seek').forEach(button=>{
        const active=time>=Number(button.dataset.start)&&time<=Number(button.dataset.end);
        button.classList.toggle('active-word',active);
        if(active)button.setAttribute('aria-current','true');else button.removeAttribute('aria-current');
    });
}
async function refreshTranscriptionConsent(){
    const button=$('revokeTranscriptionConsent');
    if(!button||!activeTranscript)return;
    try{
        const data=await studioApi('/api/transcriptions/consents');
        const active=(data.consents||[]).find(item=>item.asset_id===activeTranscript.asset_id&&!item.revoked_at);
        button.dataset.consentId=active?active.id:'';
        button.disabled=!active;
    }catch{button.disabled=true;}
}
$('revokeTranscriptionConsent').onclick=async()=>{
    const button=$('revokeTranscriptionConsent'),id=button.dataset.consentId;
    if(!id)return;
    if(!confirm('Revoke ElevenLabs permission for future transcription and alignment requests on this source audio?'))return;
    button.disabled=true;
    try{
        await studioApi('/api/transcriptions/consents/'+encodeURIComponent(id)+'/revoke',{method:'POST'});
        $('transcriptionStatus').textContent='Provider consent revoked. Future transcription or alignment transfers for this audio are blocked until new consent is granted.';
        button.dataset.consentId='';
    }catch(error){$('transcriptionStatus').textContent='Could not revoke provider consent: '+error.message;button.disabled=false;}
};
function subtitleTime(value,comma=true){
    const ms=Math.max(0,Math.round(Number(value||0)*1000)),hours=Math.floor(ms/3600000),minutes=Math.floor(ms%3600000/60000),seconds=Math.floor(ms%60000/1000),millis=ms%1000;
    return String(hours).padStart(2,'0')+':'+String(minutes).padStart(2,'0')+':'+String(seconds).padStart(2,'0')+(comma?',':'.')+String(millis).padStart(3,'0');
}
function exportTimedTranscript(kind){
    if(!activeTranscript)return;
    const words=(activeTranscript.words||[]).filter(w=>w.type==='word'||!w.type);
    if(!words.length){$('transcriptionStatus').textContent='Run transcription or forced alignment before exporting timed subtitles.';return;}
    const groups=[];let current=[];
    for(const word of words){current.push(word);if(/[.!?]$/.test(word.text)||current.length>=10){groups.push(current);current=[];}}
    if(current.length)groups.push(current);
    const lines=groups.map((group,index)=>{
        const start=group[0].start,end=group[group.length-1].end,text=group.map(w=>w.text).join(' ');
        return kind==='srt'?(index+1)+'\n'+subtitleTime(start)+' --> '+subtitleTime(end)+'\n'+text:
            subtitleTime(start,false)+' --> '+subtitleTime(end,false)+'\n'+text;
    });
    const body=kind==='srt'?lines.join('\n\n')+'\n':'WEBVTT\n\n'+lines.join('\n\n')+'\n';
    const blob=new Blob([body],{type:kind==='srt'?'application/x-subrip':'text/vtt'}),url=URL.createObjectURL(blob);
    const link=document.createElement('a');link.href=url;link.download='rebirth-transcript.'+kind;link.click();URL.revokeObjectURL(url);
}
async function waitForTranscriptionJob(jobId,status){
    for(let attempt=0;attempt<1200;attempt++){
        await new Promise(resolve=>setTimeout(resolve,1500));
        const current=await studioApi('/api/transcriptions/jobs/'+encodeURIComponent(jobId));
        status.textContent='Speech job '+current.state.toLowerCase()+'.';
        if(current.state==='COMPLETED')return current;
        if(current.state==='FAILED'||current.state==='CANCELLED')throw Error(current.error_message||('Speech job ended with '+current.state+'.'));
    }
    throw Error('Speech processing is still running. The durable job remains in project history.');
}
$('runTranscription').onclick=async()=>{
    const file=$('transcriptionAudio').files[0],status=$('transcriptionStatus'),button=$('runTranscription');
    if(!file){status.textContent='Choose an audio file first.';return;}
    if(!$('transcriptionRights').checked||!$('transcriptionProviderConsent').checked){status.textContent='Both rights confirmation and explicit ElevenLabs authorization are required.';return;}
    if(!await saveCloudProject()||!project.cloudId){status.textContent='Sign in and save this project to the cloud before transcription.';return;}
    button.disabled=true;
    try{
        transcriptionRequestKey=transcriptionRequestKey||((globalThis.crypto&&crypto.randomUUID)?crypto.randomUUID():'stt-'+Date.now()+'-'+Math.random().toString(36).slice(2));
        const form=new FormData();form.append('project_id',project.cloudId);form.append('provider_processing_authorized','true');
        form.append('rights_confirmed','true');form.append('idempotency_key',transcriptionRequestKey);form.append('file',file,file.name);
        status.textContent='Uploading source audio securely and calculating its duration on the server…';
        let response=await fetch('/api/transcriptions',{method:'POST',headers:{'X-CSRF-Token':await csrfValue()},body:form,credentials:'same-origin'});
        let result=await response.json().catch(()=>({}));
        if(response.status===409&&result.detail&&result.detail.code==='cost_confirmation_required'){
            const detail=result.detail;
            const approved=confirm('ElevenLabs Scribe v3 transcription cost approval\nDuration: '+detail.duration_seconds+' seconds\nEstimated cost: $'+detail.estimated_cost_usd+' USD\nThe amount is calculated from server-probed media duration and configured plan rate. Continue?');
            if(!approved){status.textContent='Cancelled before provider submission. No metered request was made.';return;}
            form.append('confirm_cost','true');form.append('confirmed_cost_usd',detail.estimated_cost_usd);
            response=await fetch('/api/transcriptions',{method:'POST',headers:{'X-CSRF-Token':await csrfValue()},body:form,credentials:'same-origin'});
            result=await response.json().catch(()=>({}));
        }
        if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:JSON.stringify(result.detail||'Could not queue transcription.'));
        transcriptionRequestKey=null;
        status.textContent='Audio stored privately. Waiting for the Scribe v3 transcription job…';
        const completed=await waitForTranscriptionJob(result.job_id,status);
        if(!completed.transcript_id)throw Error('Transcription completed without a transcript record.');
        activeTranscript=await studioApi('/api/transcriptions/'+encodeURIComponent(completed.transcript_id));
        $('transcriptEditor').value=activeTranscript.text;
        $('saveTranscript').disabled=false;$('alignTranscript').disabled=false;
        $('downloadTranscriptVtt').disabled=!(activeTranscript.words||[]).length;
        $('downloadTranscriptSrt').disabled=!(activeTranscript.words||[]).length;
        renderTranscriptWords(activeTranscript.words||[]);
        await refreshTranscriptionConsent();
        status.textContent='Scribe v3 transcription saved. '+(activeTranscript.words||[]).length+' timestamped tokens; language '+(activeTranscript.language_code||'not detected')+'.';
    }catch(error){status.textContent='Transcription failed: '+error.message;}
    finally{button.disabled=false;}
};
$('saveTranscript').onclick=async()=>{
    if(!activeTranscript)return;
    const button=$('saveTranscript');button.disabled=true;
    try{
        activeTranscript=await studioApi('/api/transcriptions/'+encodeURIComponent(activeTranscript.id),{
            method:'PATCH',body:JSON.stringify({text:$('transcriptEditor').value})
        });
        renderTranscriptWords(activeTranscript.words||[]);
        $('alignTranscript').disabled=false;$('downloadTranscriptVtt').disabled=true;$('downloadTranscriptSrt').disabled=true;
        $('transcriptionStatus').textContent='Transcript edits saved. Run forced alignment to refresh the word timings.';
    }catch(error){$('transcriptionStatus').textContent='Could not save transcript: '+error.message;}
    finally{button.disabled=false;}
};
$('alignTranscript').onclick=async()=>{
    if(!activeTranscript)return;
    const button=$('alignTranscript'),status=$('transcriptionStatus');button.disabled=true;
    try{
        alignmentRequestKey=alignmentRequestKey||((globalThis.crypto&&crypto.randomUUID)?crypto.randomUUID():'align-'+Date.now()+'-'+Math.random().toString(36).slice(2));
        const path='/api/transcriptions/'+encodeURIComponent(activeTranscript.id)+'/align';
        const headers={'Idempotency-Key':alignmentRequestKey};
        let task;
        try{
            task=await studioApi(path,{method:'POST',headers,body:JSON.stringify({confirm_cost:false})});
        }catch(error){
            if(error.status!==409||!error.detail||error.detail.code!=='cost_confirmation_required')throw error;
            const approved=confirm('ElevenLabs forced-alignment cost approval\nAudio duration: '+error.detail.duration_seconds+' seconds\nEstimated cost: $'+error.detail.estimated_cost_usd+' USD\nContinue?');
            if(!approved){status.textContent='Alignment cancelled before provider submission.';return;}
            task=await studioApi(path,{method:'POST',headers,body:JSON.stringify({
                confirm_cost:true,confirmed_cost_usd:error.detail.estimated_cost_usd
            })});
        }
        alignmentRequestKey=null;
        status.textContent='Forced alignment queued…';
        const completed=await waitForTranscriptionJob(task.job_id,status);
        activeTranscript=await studioApi('/api/transcriptions/'+encodeURIComponent(completed.transcript_id));
        renderTranscriptWords(activeTranscript.words||[]);
        await refreshTranscriptionConsent();
        $('downloadTranscriptVtt').disabled=!(activeTranscript.words||[]).length;
        $('downloadTranscriptSrt').disabled=!(activeTranscript.words||[]).length;
        status.textContent='Forced alignment completed. '+(activeTranscript.words||[]).length+' word timing records; alignment loss '+(activeTranscript.alignment_loss??'not supplied')+'.';
    }catch(error){status.textContent='Forced alignment failed: '+error.message;}
    finally{button.disabled=false;}
};
$('downloadTranscriptVtt').onclick=()=>exportTimedTranscript('vtt');
$('downloadTranscriptSrt').onclick=()=>exportTimedTranscript('srt');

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
        audioItems.push({name:file.name,url,file,duration,sourceDuration:duration,trimStart:0,trimEnd:duration,fadeIn:0,fadeOut:0});
    }

    renderTracks();
    e.target.value='';
};

function createTrackEffects(context,input,output,item){
    const low=context.createBiquadFilter();low.type='lowshelf';low.frequency.value=120;low.gain.value=Number(item.bass)||0;
    const mid=context.createBiquadFilter();mid.type='peaking';mid.frequency.value=1000;mid.Q.value=0.8;mid.gain.value=Number(item.mid)||0;
    const high=context.createBiquadFilter();high.type='highshelf';high.frequency.value=8000;high.gain.value=Number(item.treble)||0;
    const comp=context.createDynamicsCompressor();
    comp.threshold.value=item.compressor?-24:0;comp.knee.value=item.compressor?20:0;comp.ratio.value=item.compressor?3:1;comp.attack.value=0.003;comp.release.value=0.22;
    const envelope=context.createGain();
    const reverb=context.createConvolver();
    const impulse=context.createBuffer(2,Math.floor(context.sampleRate*1.6),context.sampleRate);
    for(let ch=0;ch<2;ch++){const data=impulse.getChannelData(ch);for(let i=0;i<data.length;i++)data[i]=(Math.random()*2-1)*Math.pow(1-i/data.length,3);}
    reverb.buffer=impulse;
    const reverbWet=context.createGain();reverbWet.gain.value=Math.max(0,Math.min(.5,Number(item.reverb)||0));
    const delay=context.createDelay(1);delay.delayTime.value=.28;
    const feedback=context.createGain();feedback.gain.value=.22;
    const delayWet=context.createGain();delayWet.gain.value=Math.max(0,Math.min(.5,Number(item.delay)||0));
    input.connect(low);low.connect(mid);mid.connect(high);high.connect(comp);
    comp.connect(envelope);
    comp.connect(reverb);reverb.connect(reverbWet);reverbWet.connect(envelope);
    comp.connect(delay);delay.connect(feedback);feedback.connect(delay);delay.connect(delayWet);delayWet.connect(envelope);
    envelope.connect(output);
    return {low,mid,high,compressor:comp,envelope,reverb,reverbWet,delay,feedback,delayWet};
}
function createMasterBus(context,settings=project){
    const input=context.createGain();
    const limiter=context.createDynamicsCompressor();
    const output=context.destination;
    const bus={input,limiter};
    input.connect(limiter);limiter.connect(output);
    applyMasterSettings(bus,settings);
    return bus;
}
function applyMasterSettings(bus,settings=project){
    if(!bus)return;
    const gainDb=Math.max(-12,Math.min(6,Number(settings.masterGainDb)||0));
    bus.input.gain.value=Math.pow(10,gainDb/20);
    const enabled=settings.masterLimiterEnabled!==false;
    const ceiling=Math.max(-6,Math.min(-1,Number(settings.masterLimiterCeilingDb??-1)));
    bus.limiter.threshold.value=enabled?ceiling:0;
    bus.limiter.knee.value=enabled?0:0;
    bus.limiter.ratio.value=enabled?20:1;
    bus.limiter.attack.value=.003;
    bus.limiter.release.value=.12;
}
function ensureProjectAudioNodes(item){
    if(!item.player){
        item.player=new Audio(item.url);item.player.preload='auto';
    }
    if(!projectAudioContext)projectAudioContext=new (window.AudioContext||window.webkitAudioContext)();
    if(!projectMasterBus)projectMasterBus=createMasterBus(projectAudioContext,project);
    if(!item.sourceNode){
        item.sourceNode=projectAudioContext.createMediaElementSource(item.player);
        item.gainNode=projectAudioContext.createGain();
        item.panNode=projectAudioContext.createStereoPanner();
        item.sourceNode.connect(item.gainNode);
        item.effects=createTrackEffects(projectAudioContext,item.gainNode,item.panNode,item);
        item.envelopeNode=item.effects.envelope;item.panNode.connect(projectMasterBus.input);
    }
    applyProjectTrackMix(item);
}
function applyMasterControls(){project.masterGainDb=Number($('masterGain')?.value??0);project.masterLimiterEnabled=$('masterLimiter')?.checked!==false;project.masterLimiterCeilingDb=Number($('masterLimiterCeiling')?.value??-1);if(projectMasterBus)applyMasterSettings(projectMasterBus,project);persist();const readout=$('masterGainReadout');if(readout)readout.textContent=project.masterGainDb.toFixed(1)+' dB';}
['masterGain','masterLimiter','masterLimiterCeiling'].forEach(id=>$(id)?.addEventListener('input',applyMasterControls));
function syncMasterControls(){if($('masterGain'))$('masterGain').value=String(project.masterGainDb??0);if($('masterLimiter'))$('masterLimiter').checked=project.masterLimiterEnabled!==false;if($('masterLimiterCeiling'))$('masterLimiterCeiling').value=String(project.masterLimiterCeilingDb??-1);const readout=$('masterGainReadout');if(readout)readout.textContent=Number(project.masterGainDb??0).toFixed(1)+' dB';if(projectMasterBus)applyMasterSettings(projectMasterBus,project);}
function automationValue(points,time,key,fallback){if(!points||!points.length)return fallback;if(time<=Number(points[0].time))return Number(points[0][key]);for(let i=1;i<points.length;i++){const left=points[i-1],right=points[i];if(time<=Number(right.time)){const span=Number(right.time)-Number(left.time);const ratio=span>0?(time-Number(left.time))/span:1;return Number(left[key])+(Number(right[key])-Number(left[key]))*ratio;}}return Number(points[points.length-1][key]);}
function applyProjectTrackAutomation(item,projectTime){const local=projectTime-(Number(item.startOffset)||0);const points=item.automation||[];const gain=automationValue(points,local,'gain',1);const pan=automationValue(points,local,'pan',Number(item.pan)||0);const hasSolo=audioItems.some(track=>track.solo);if(item.gainNode)item.gainNode.gain.value=(item.muted||(hasSolo&&!item.solo)?0:Number(item.gain??1))*gain;if(item.panNode)item.panNode.pan.value=Math.max(-1,Math.min(1,pan));}
function applyProjectTrackMix(item){
    if(!item.gainNode)return;
    const hasSolo=audioItems.some(track=>track.solo);
    item.gainNode.gain.value=(item.muted||(hasSolo&&!item.solo))?0:Number(item.gain??1)*automationValue(item.automation||[],Math.max(0,projectPlayback.offset-(Number(item.startOffset)||0)),'gain',1);
    item.panNode.pan.value=Math.max(-1,Math.min(1,automationValue(item.automation||[],Math.max(0,projectPlayback.offset-(Number(item.startOffset)||0)),'pan',Number(item.pan)||0)));
    if(item.effects){item.effects.low.gain.value=Number(item.bass)||0;item.effects.mid.gain.value=Number(item.mid)||0;item.effects.high.gain.value=Number(item.treble)||0;item.effects.compressor.threshold.value=item.compressor?-24:0;item.effects.compressor.knee.value=item.compressor?20:0;item.effects.compressor.ratio.value=item.compressor?3:1;item.effects.reverbWet.gain.value=Math.max(0,Math.min(.5,Number(item.reverb)||0));item.effects.delayWet.gain.value=Math.max(0,Math.min(.5,Number(item.delay)||0));}
}
function projectDuration(){return Math.max(0,...audioItems.map(x=>(Number(x.startOffset)||0)+(Number(x.duration)||Math.max(0,(Number(x.trimEnd??x.sourceDuration??0)||0)-(Number(x.trimStart)||0)))));}
function applyProjectTrackEnvelope(item,projectTime){
    if(!item.envelopeNode)return;
    const local=projectTime-(Number(item.startOffset)||0),duration=Number(item.duration)||0;
    let level=1;
    const fadeIn=Math.min(duration,Math.max(0,Number(item.fadeIn)||0));
    const fadeOut=Math.min(duration,Math.max(0,Number(item.fadeOut)||0));
    if(fadeIn>0&&local<fadeIn)level=Math.min(level,Math.max(0,local/fadeIn));
    if(fadeOut>0&&local>duration-fadeOut)level=Math.min(level,Math.max(0,(duration-local)/fadeOut));
    item.envelopeNode.gain.value=Math.max(0,Math.min(1,level));
}
function updateProjectClock(){
    if(!projectPlayback.playing||!projectAudioContext)return;
    const time=Math.max(0,projectAudioContext.currentTime-projectPlayback.startedAt);
    projectPlayback.offset=time;
    const scrubber=$('timelineScrubber');if(scrubber)scrubber.value=String(Math.min(time,projectDuration()));
    const output=$('timelineTime');if(output)output.textContent=fmt(time)+' / '+fmt(projectDuration());
    updateActiveTranscriptWord(time);
    audioItems.forEach(item=>{
        const start=Number(item.startOffset)||0,trimStart=Number(item.trimStart)||0,end=start+(Number(item.duration)||0);
        applyProjectTrackEnvelope(item,time);applyProjectTrackAutomation(item,time);
        if(time>=start&&time<end&&item.player.paused){
            item.player.currentTime=Math.min(Number(item.trimEnd??item.sourceDuration??item.duration),trimStart+Math.max(0,time-start));
            item.player.play().catch(()=>{});
        }else if((time<start||time>=end)&&!item.player.paused)item.player.pause();
    });
    if(time>=projectDuration()){stopProjectPlayback();return;}
    projectPlayback.frame=requestAnimationFrame(updateProjectClock);
}
async function startProjectPlayback(offset=0){
    if(!audioItems.length)return;
    stopProjectPlayback();
    for(const item of audioItems)ensureProjectAudioNodes(item);
    await projectAudioContext.resume();
    projectPlayback.offset=Math.max(0,Number(offset)||0);
    projectPlayback.startedAt=projectAudioContext.currentTime-projectPlayback.offset;
    projectPlayback.playing=true;
    for(const item of audioItems){
        const start=Number(item.startOffset)||0;
        if(projectPlayback.offset>=start&&projectPlayback.offset<start+(item.duration||0)){
            item.player.currentTime=Math.min(Number(item.trimEnd??item.sourceDuration??item.duration),(Number(item.trimStart)||0)+Math.max(0,projectPlayback.offset-start));
            applyProjectTrackEnvelope(item,projectPlayback.offset);
            item.player.play().catch(()=>{});
        }else item.player.pause();
    }
    setStatus('audioStatus','Playing synchronized project mix');
    updateProjectClock();
}
function stopProjectPlayback(){
    projectPlayback.playing=false;
    if(projectPlayback.frame)cancelAnimationFrame(projectPlayback.frame);
    projectPlayback.frame=0;
    audioItems.forEach(item=>{if(item.player)item.player.pause();});
}
function seekProjectTime(time){
    const next=Math.max(0,Math.min(Number(time)||0,projectDuration()));
    const wasPlaying=projectPlayback.playing;
    projectPlayback.offset=next;
    const scrubber=$('timelineScrubber');if(scrubber)scrubber.value=String(next);
    const output=$('timelineTime');if(output)output.textContent=fmt(next)+' / '+fmt(projectDuration());
    audioItems.forEach(item=>{
        ensureProjectAudioNodes(item);
        item.player.currentTime=Math.min(Number(item.trimEnd??item.sourceDuration??item.duration),Number(item.trimStart||0)+Math.max(0,next-(Number(item.startOffset)||0)));
        applyProjectTrackEnvelope(item,next);
        if(next<(Number(item.startOffset)||0)||(next>=(Number(item.startOffset)||0)+(item.duration||0)))item.player.pause();
    });
    updateActiveTranscriptWord(next);
    if(wasPlaying)startProjectPlayback(next);
}
function renderTracks(){
    const el=$('audioTracks');el.replaceChildren();el.className=audioItems.length?'tracks':'tracks empty';
    renderVisualizerAudioOptions();
    if(!audioItems.length){el.textContent='Import audio or record a vocal take to begin.';return;}
    const total=projectDuration();
    const panel=document.createElement('div');panel.className='timeline-panel';
    const heading=document.createElement('div');heading.className='timeline-heading';
    const title=document.createElement('b');title.textContent='Project timeline';
    const time=document.createElement('output');time.id='timelineTime';time.textContent=fmt(projectPlayback.offset)+' / '+fmt(total);
    heading.append(title,time);
    const scrubber=document.createElement('input');scrubber.id='timelineScrubber';scrubber.className='timeline-scrubber';scrubber.type='range';scrubber.min='0';scrubber.max=String(Math.max(.01,total));scrubber.step='.01';scrubber.value=String(Math.min(projectPlayback.offset,total));scrubber.setAttribute('aria-label','Project timeline position');
    scrubber.oninput=()=>seekProjectTime(Number(scrubber.value));
    const ruler=document.createElement('div');ruler.className='timeline-ruler';const left=document.createElement('span');left.textContent='00:00';const right=document.createElement('span');right.textContent=fmt(total);ruler.append(left,right);
    panel.append(heading,scrubber,ruler);
    el.append(panel);
    audioItems.forEach((x,i)=>{
        x.sourceDuration=Number(x.sourceDuration)||Number(x.duration)||0;x.trimStart=Math.max(0,Number(x.trimStart)||0);x.trimEnd=Number(x.trimEnd??x.sourceDuration);if(!Number.isFinite(x.trimEnd)||x.trimEnd>x.sourceDuration)x.trimEnd=x.sourceDuration;if(x.trimEnd<=x.trimStart){x.trimStart=0;x.trimEnd=x.sourceDuration;}x.duration=Math.max(0,x.trimEnd-x.trimStart);x.fadeIn=Math.min(x.duration,Math.max(0,Number(x.fadeIn)||0));x.fadeOut=Math.min(x.duration,Math.max(0,Number(x.fadeOut)||0));x.bass=Number(x.bass)||0;x.mid=Number(x.mid)||0;x.treble=Number(x.treble)||0;x.compressor=!!x.compressor;x.reverb=Math.max(0,Math.min(.5,Number(x.reverb)||0));x.delay=Math.max(0,Math.min(.5,Number(x.delay)||0));x.startOffset=Number(x.startOffset)||0;x.gain=Number(x.gain??1);x.pan=Number(x.pan)||0;x.muted=!!x.muted;x.solo=!!x.solo;x.role=['vocal','instrumental','other'].includes(x.role)?x.role:'other';x.automation=Array.isArray(x.automation)?x.automation.filter(p=>Number.isFinite(Number(p.time))&&Number(p.time)>=0&&Number.isFinite(Number(p.gain))&&Number(p.gain)>=0&&Number(p.gain)<=1.5&&Number.isFinite(Number(p.pan))&&Number(p.pan)>=-1&&Number(p.pan)<=1).sort((a,b)=>a.time-b.time):[];
        const row=document.createElement('div');row.className='track audio-timeline-track';
        const name=document.createElement('span');name.className='track-name';name.textContent=x.name;
        const offset=document.createElement('label');offset.className='track-offset';offset.textContent='Start';
        const offsetInput=document.createElement('input');offsetInput.type='number';offsetInput.min='0';offsetInput.step='.1';offsetInput.value=String(x.startOffset);offsetInput.setAttribute('aria-label','Start offset for '+x.name);
        offsetInput.onchange=()=>{x.startOffset=Math.max(0,Number(offsetInput.value)||0);renderTracks();persist();};
        offset.append(offsetInput);
        const meta=document.createElement('small');meta.textContent=fmt(x.duration);const roleLabel=document.createElement('label');roleLabel.textContent='Track type';const role=document.createElement('select');role.setAttribute('aria-label','Track type for '+x.name);[['other','Other'],['vocal','Vocal'],['instrumental','Instrumental']].forEach(([value,label])=>{const option=document.createElement('option');option.value=value;option.textContent=label;role.append(option);});role.value=x.role;role.onchange=()=>{x.role=role.value;persist();};roleLabel.append(role);
        const lane=document.createElement('div');lane.className='audio-clip-lane clip-bar';lane.style.width=Math.max(18,Math.min(100,(x.duration/Math.max(.01,total))*100))+'%';lane.textContent=x.name;
        const mix=document.createElement('div');mix.className='track-mix-controls';
        const gainLabel=document.createElement('label');gainLabel.textContent='Gain';
        const gain=document.createElement('input');gain.type='range';gain.min='0';gain.max='1.5';gain.step='.01';gain.value=String(x.gain);gain.setAttribute('aria-label','Gain for '+x.name);
        const gainOut=document.createElement('output');gainOut.textContent=Math.round(x.gain*100)+'%';
        gain.oninput=()=>{x.gain=Number(gain.value);gainOut.textContent=Math.round(x.gain*100)+'%';ensureProjectAudioNodes(x);applyProjectTrackMix(x);persist();};
        const panLabel=document.createElement('label');panLabel.textContent='Pan';
        const pan=document.createElement('input');pan.type='range';pan.min='-1';pan.max='1';pan.step='.01';pan.value=String(x.pan);pan.setAttribute('aria-label','Pan for '+x.name);
        const panOut=document.createElement('output');panOut.textContent=x.pan.toFixed(2);
        pan.oninput=()=>{x.pan=Number(pan.value);panOut.textContent=x.pan.toFixed(2);ensureProjectAudioNodes(x);applyProjectTrackMix(x);persist();};
        gainLabel.append(gain,gainOut);panLabel.append(pan,panOut);mix.append(gainLabel,panLabel);
        const mute=document.createElement('button');mute.type='button';mute.textContent=x.muted?'Unmute':'Mute';mute.setAttribute('aria-pressed',String(x.muted));mute.onclick=()=>{x.muted=!x.muted;applyProjectTrackMix(x);renderTracks();persist();};
        const solo=document.createElement('button');solo.type='button';solo.textContent=x.solo?'Unsolo':'Solo';solo.setAttribute('aria-pressed',String(x.solo));solo.onclick=()=>{x.solo=!x.solo;audioItems.forEach(applyProjectTrackMix);renderTracks();persist();};
        const edits=document.createElement('div');edits.className='track-edit-controls';
        const trimStartLabel=document.createElement('label');trimStartLabel.textContent='In (s)';const trimStart=document.createElement('input');trimStart.type='number';trimStart.min='0';trimStart.max=String(x.sourceDuration);trimStart.step='.01';trimStart.value=x.trimStart.toFixed(2);trimStart.setAttribute('aria-label','Trim start for '+x.name);trimStartLabel.append(trimStart);
        const trimEndLabel=document.createElement('label');trimEndLabel.textContent='Out (s)';const trimEnd=document.createElement('input');trimEnd.type='number';trimEnd.min='0';trimEnd.max=String(x.sourceDuration);trimEnd.step='.01';trimEnd.value=x.trimEnd.toFixed(2);trimEnd.setAttribute('aria-label','Trim end for '+x.name);trimEndLabel.append(trimEnd);
        const fadeInLabel=document.createElement('label');fadeInLabel.textContent='Fade in';const fadeIn=document.createElement('input');fadeIn.type='number';fadeIn.min='0';fadeIn.max=String(x.duration);fadeIn.step='.05';fadeIn.value=x.fadeIn.toFixed(2);fadeIn.setAttribute('aria-label','Fade in for '+x.name);fadeInLabel.append(fadeIn);
        const fadeOutLabel=document.createElement('label');fadeOutLabel.textContent='Fade out';const fadeOut=document.createElement('input');fadeOut.type='number';fadeOut.min='0';fadeOut.max=String(x.duration);fadeOut.step='.05';fadeOut.value=x.fadeOut.toFixed(2);fadeOut.setAttribute('aria-label','Fade out for '+x.name);fadeOutLabel.append(fadeOut);
        const applyEdit=()=>{const a=Number(trimStart.value),b=Number(trimEnd.value);if(!Number.isFinite(a)||!Number.isFinite(b)||a<0||b>x.sourceDuration||b-a<.05){setStatus('audioStatus','Trim range must be at least 0.05 seconds and stay within the source clip.');renderTracks();return;}x.trimStart=a;x.trimEnd=b;x.duration=b-a;x.fadeIn=Math.min(x.duration,Math.max(0,Number(fadeIn.value)||0));x.fadeOut=Math.min(x.duration,Math.max(0,Number(fadeOut.value)||0));if(x.player)x.player.currentTime=x.trimStart;renderTracks();persist();setStatus('audioStatus','Non-destructive trim and fade settings saved. Original source audio is unchanged.');};
        [trimStart,trimEnd,fadeIn,fadeOut].forEach(input=>input.onchange=applyEdit);
        const split=document.createElement('button');split.type='button';split.textContent='Split at playhead';split.setAttribute('aria-label','Split '+x.name+' at playhead');split.onclick=()=>{const local=projectPlayback.offset-x.startOffset;if(local<.05||local>x.duration-.05){setStatus('audioStatus','Move the project playhead inside this clip before splitting.');return;}stopProjectPlayback();const sourceSplit=x.trimStart+local;const right={...x,name:x.name+' (split)',startOffset:projectPlayback.offset,trimStart:sourceSplit,trimEnd:x.trimEnd,duration:x.trimEnd-sourceSplit,fadeIn:0,fadeOut:x.fadeOut,automation:(x.automation||[]).filter(point=>Number(point.time)>local).map(point=>({...point,time:Number(point.time)-local})),player:null,sourceNode:null,gainNode:null,envelopeNode:null,panNode:null};x.automation=(x.automation||[]).filter(point=>Number(point.time)<=local);x.trimEnd=sourceSplit;x.duration=local;x.fadeOut=0;audioItems.splice(i+1,0,right);renderTracks();persist();setStatus('audioStatus','Clip split non-destructively at '+projectPlayback.offset.toFixed(2)+' seconds.');};
        const remove=document.createElement('button');remove.type='button';remove.textContent='Remove';remove.onclick=()=>{if(x.player){x.player.pause();x.player.src='';}audioItems.splice(i,1);renderTracks();persist();};
        edits.append(trimStartLabel,trimEndLabel,fadeInLabel,fadeOutLabel,split);
        const automationBox=document.createElement('div');automationBox.className='track-automation-controls';const automationTitle=document.createElement('b');automationTitle.textContent='Volume / pan automation';const automationTime=document.createElement('input');automationTime.type='number';automationTime.min='0';automationTime.max=String(x.duration);automationTime.step='.01';automationTime.value=Math.min(x.duration,Math.max(0,projectPlayback.offset-x.startOffset)).toFixed(2);automationTime.setAttribute('aria-label','Automation time for '+x.name);const automationGain=document.createElement('input');automationGain.type='number';automationGain.min='0';automationGain.max='150';automationGain.step='1';automationGain.value=String(Math.round(x.gain*100));automationGain.setAttribute('aria-label','Automation volume for '+x.name);const automationPan=document.createElement('input');automationPan.type='number';automationPan.min='-100';automationPan.max='100';automationPan.step='1';automationPan.value=String(Math.round(x.pan*100));automationPan.setAttribute('aria-label','Automation pan for '+x.name);const addAutomation=document.createElement('button');addAutomation.type='button';addAutomation.textContent='Add automation point';addAutomation.onclick=()=>{const time=Number(automationTime.value),gain=Number(automationGain.value)/100,pan=Number(automationPan.value)/100;if(!Number.isFinite(time)||time<0||time>x.duration||!Number.isFinite(gain)||gain<0||gain>1.5||!Number.isFinite(pan)||pan< -1||pan>1){setStatus('audioStatus','Automation time must be inside the clip; volume 0–150% and pan −100% to +100%.');return;}x.automation=x.automation.filter(p=>Math.abs(Number(p.time)-time)>.005);x.automation.push({time,gain,pan});x.automation.sort((a,b)=>a.time-b.time);persist();renderTracks();setStatus('audioStatus','Automation point saved. Values interpolate linearly between points.');};const clearAutomation=document.createElement('button');clearAutomation.type='button';clearAutomation.textContent='Clear automation';clearAutomation.onclick=()=>{x.automation=[];persist();renderTracks();};const automationList=document.createElement('small');automationList.textContent=x.automation.length?x.automation.map(p=>Number(p.time).toFixed(2)+'s: '+Math.round(p.gain*100)+'%, pan '+Math.round(p.pan*100)+'%').join(' · '):'No automation points; base volume and pan remain constant.';automationBox.append(automationTitle,automationTime,automationGain,automationPan,addAutomation,clearAutomation,automationList);const fx=document.createElement('div');fx.className='track-effects-controls';
        const addFxRange=(label,key,min,max,step,suffix)=>{const wrap=document.createElement('label');wrap.textContent=label;const input=document.createElement('input');input.type='range';input.min=String(min);input.max=String(max);input.step=String(step);input.value=String(x[key]??0);input.setAttribute('aria-label',label+' for '+x.name);const out=document.createElement('output');out.textContent=Number(x[key]??0).toFixed(suffix==='dB'?1:2)+suffix;input.oninput=()=>{x[key]=Number(input.value);out.textContent=Number(x[key]).toFixed(suffix==='dB'?1:2)+suffix;ensureProjectAudioNodes(x);applyProjectTrackMix(x);persist();};wrap.append(input,out);fx.append(wrap);};
        addFxRange('Bass','bass',-12,12,.5,'dB');addFxRange('Mid','mid',-12,12,.5,'dB');addFxRange('Treble','treble',-12,12,.5,'dB');addFxRange('Reverb','reverb',0,.5,.01,'');addFxRange('Delay','delay',0,.5,.01,'');
        const compLabel=document.createElement('label');const comp=document.createElement('input');comp.type='checkbox';comp.checked=!!x.compressor;comp.setAttribute('aria-label','Compressor for '+x.name);comp.onchange=()=>{x.compressor=comp.checked;ensureProjectAudioNodes(x);applyProjectTrackMix(x);persist();};compLabel.append(comp,document.createTextNode('Compressor'));fx.append(compLabel);
        row.append(name,offset,meta,roleLabel,lane,mix,mute,solo,edits,automationBox,fx,remove);el.append(row);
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
    if(visualizerFrame){cancelAnimationFrame(visualizerFrame);visualizerFrame=null;}
    if(visualizerRecorder&&visualizerRecorder.state==='recording'){
        // Ask MediaRecorder to finalize the muxed streams before pausing the
        // source element, so the final Opus packet can be flushed cleanly.
        visualizerRecorder.stop();
        audio.pause();
    }else{
        audio.pause();
        $('startAudioVisualizer').disabled=false;$('stopAudioVisualizer').disabled=true;
    }
}
$('startAudioVisualizer').onclick=startAudioVisualizer;
$('stopAudioVisualizer').onclick=stopAudioVisualizer;

$('playAll').onclick=()=>startProjectPlayback(projectPlayback.offset||0).catch(error=>setStatus('audioStatus','Playback failed: '+error.message));
$('stopAudio').onclick=()=>{stopProjectPlayback();setStatus('audioStatus','Stopped');};

$('exportWav').onclick=()=>exportAudioSet('mix');
$('exportVocalWav').onclick=()=>exportAudioSet('vocal');
$('exportInstrumentalWav').onclick=()=>exportAudioSet('instrumental');
$('exportTrackStems').onclick=()=>exportAudioSet('stems');
async function exportAudioSet(mode){
    if(!audioItems.length){setStatus('audioStatus','Import at least one audio track before exporting.');return;}
    const buttons=['exportWav','exportVocalWav','exportInstrumentalWav','exportTrackStems'].map(id=>$(id));
    buttons.forEach(button=>{if(button)button.disabled=true;});
    try{
        const sampleRate=44100,maxDuration=180,total=projectDuration();
        if(!Number.isFinite(total)||total<=0||total>maxDuration)throw Error('Audio export supports project timelines up to 3 minutes per render.');
        if(audioItems.length>16)throw Error('Audio export supports up to 16 audio tracks at once.');
        const selectedItems=mode==='vocal'?audioItems.filter(item=>item.role==='vocal'):mode==='instrumental'?audioItems.filter(item=>item.role==='instrumental'):audioItems;
        if(!selectedItems.length)throw Error(mode==='stems'?'No audio tracks to export.':'No tracks are tagged as '+mode+'. Set each track type in the Audio Editor first.');
        const soloExists=mode==='mix'&&audioItems.some(item=>item.solo);
        const decodedTracks=[];
        const decodeContext=new (window.AudioContext||window.webkitAudioContext)({sampleRate});
        try{
            for(const item of selectedItems){
                let bytes;
                if(item.blob instanceof Blob)bytes=await item.blob.arrayBuffer();
                else if(item.file instanceof Blob)bytes=await item.file.arrayBuffer();
                else{
                    const response=await fetch(item.url,{credentials:'same-origin'});
                    if(!response.ok)throw Error('Could not retrieve source audio '+item.name+' ('+response.status+').');
                    bytes=await response.arrayBuffer();
                }
                decodedTracks.push({item,buffer:await decodeContext.decodeAudioData(bytes)});
            }
        }finally{await decodeContext.close();}
        const effectTail=decodedTracks.some(({item})=>(Number(item.reverb)||0)>0||(Number(item.delay)||0)>0)?2.2:0;
        const renderDuration=total+effectTail;
        if(renderDuration>maxDuration)throw Error('The selected effect tails would exceed the 3-minute render limit. Shorten the project or reduce reverb/delay.');
        const frames=Math.ceil(renderDuration*sampleRate);
        if(frames*2*4>256*1024*1024)throw Error('Estimated audio render memory exceeds the 256 MiB safety limit.');
        const Offline=window.OfflineAudioContext||window.webkitOfflineAudioContext;
        if(!Offline)throw Error('Offline audio rendering is not supported by this browser.');
        const renderOne=async tracks=>{
            const offline=new Offline(2,frames,sampleRate);
            const offlineMaster=mode==='stems'?null:createMasterBus(offline,project);
            tracks.forEach(({item,buffer})=>{
                if((item.muted&&mode!=='stems')||(soloExists&&!item.solo))return;
                const offset=Math.max(0,Number(item.startOffset)||0);
                if(offset>=total)return;
                const source=offline.createBufferSource();source.buffer=buffer;
                const gain=offline.createGain();gain.gain.value=Math.max(0,Math.min(1.5,Number(item.gain??1)));
                const pan=offline.createStereoPanner();pan.pan.value=Math.max(-1,Math.min(1,Number(item.pan)||0));
                source.connect(gain);
                const trimStart=Math.max(0,Math.min(buffer.duration,Number(item.trimStart)||0));
                const trimEnd=Math.max(trimStart,Math.min(buffer.duration,Number(item.trimEnd??buffer.duration)));
                const clipDuration=Math.min(trimEnd-trimStart,total-offset);
                if(clipDuration<=0)return;
                const fx=createTrackEffects(offline,gain,pan,item);const envelope=fx.envelope;pan.connect(offlineMaster?offlineMaster.input:offline.destination);
                const automation=(item.automation||[]).filter(point=>Number(point.time)>=0&&Number(point.time)<=clipDuration).sort((a,b)=>a.time-b.time);
                if(automation.length){
                    gain.gain.setValueAtTime(Math.max(0,Math.min(1.5,Number(item.gain??1)*automationValue(automation,0,'gain',1))),offset);
                    pan.pan.setValueAtTime(Math.max(-1,Math.min(1,automationValue(automation,0,'pan',Number(item.pan)||0))),offset);
                    automation.forEach(point=>{
                        gain.gain.linearRampToValueAtTime(Math.max(0,Math.min(1.5,Number(item.gain??1)*Number(point.gain))),offset+Number(point.time));
                        pan.pan.linearRampToValueAtTime(Math.max(-1,Math.min(1,Number(point.pan))),offset+Number(point.time));
                    });
                }
                const fadeIn=Math.min(clipDuration,Math.max(0,Number(item.fadeIn)||0));
                const fadeOut=Math.min(clipDuration,Math.max(0,Number(item.fadeOut)||0));
                envelope.gain.setValueAtTime(fadeIn>0?0:1,offset);
                if(fadeIn>0)envelope.gain.linearRampToValueAtTime(1,offset+fadeIn);
                if(fadeOut>0){envelope.gain.setValueAtTime(1,Math.max(offset+fadeIn,offset+clipDuration-fadeOut));envelope.gain.linearRampToValueAtTime(0,offset+clipDuration);}
                source.start(offset,trimStart,clipDuration);
            });
            return offline.startRendering();
        };
        const normalize=mode!=='stems'&&$('normalizeMix')?.checked===true;
        const targetDb=Number($('normalizeTarget')?.value??-1),targetPeak=Math.pow(10,targetDb/20);
        const exportRendered=async(tracks,suffix)=>{
            setStatus('audioStatus','Rendering '+suffix+'…');
            const rendered=await renderOne(tracks);
            let peak=0;
            for(let channel=0;channel<rendered.numberOfChannels;channel++){
                const samples=rendered.getChannelData(channel);
                for(let i=0;i<samples.length;i++)peak=Math.max(peak,Math.abs(samples[i]));
            }
            const normalizationGain=normalize&&peak>0?Math.min(1000,targetPeak/peak):1;
            const wav=audioBufferToWav(rendered,normalizationGain);
            const base=(project.name||'rebirth-project').replace(/[^a-z0-9-_]+/gi,'-').replace(/^-+|-+$/g,'')||'rebirth-project';
            downloadBlob(new Blob([wav],{type:'audio/wav'}),base+suffix+'.wav');
            return wav.byteLength;
        };
        if(mode==='stems'){
            for(const track of decodedTracks){
                const suffix='-'+track.item.name.replace(/[^a-z0-9-_]+/gi,'-').replace(/^-+|-+$/g,'');
                await exportRendered([track],suffix);
            }
            setStatus('audioStatus','Exported '+decodedTracks.length+' individual stereo 44.1 kHz, 16-bit PCM WAV stems. Each stem preserves its track effects and automation.');
        }else{
            const suffix=mode==='vocal'?'-vocals':mode==='instrumental'?'-instrumental':'-mix';
            await exportRendered(decodedTracks,suffix);
            setStatus('audioStatus','Exported '+decodedTracks.length+' selected tracks as a stereo 44.1 kHz, 16-bit PCM WAV '+mode+' render.');
        }
    }catch(error){setStatus('audioStatus','Audio export failed: '+error.message);}
    finally{buttons.forEach(button=>{if(button)button.disabled=false;});}
}

function audioBufferToWav(buffer, outputGain=1){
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
            let s=Math.max(-1,Math.min(1,buffer.getChannelData(c)[i]*outputGain));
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

let activeDurableRenderJobId=null;

async function uploadVideoClipsToCloud(){
    const status=$('renderUploadStatus'),button=$('uploadVideoClipsCloud');
    if(!$('renderSourceRights').checked){
        status.textContent='Confirm that you have rights to store and process these video clips.';
        return;
    }
    const pending=videoItems.filter(item=>item.file&&!item.cloudAssetId);
    if(!pending.length){
        status.textContent='All selected clips already have verified cloud asset IDs.';
        return;
    }
    button.disabled=true;
    try{
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before uploading clips.');
        const uploaded=[];
        for(let index=0;index<pending.length;index++){
            const item=pending[index],file=item.file;
            if(file.size<=0||file.size>250*1024*1024)throw Error(file.name+' exceeds the 250 MiB per-clip limit.');
            const mime=file.type||({mp4:'video/mp4',mov:'video/quicktime',m4v:'video/mp4',webm:'video/webm'}[String(file.name).toLowerCase().split('.').pop()]||'');
            if(!['video/mp4','video/quicktime','video/webm'].includes(mime))throw Error('Unsupported video format for '+file.name+'. Use MP4, MOV or WebM.');
            status.textContent='Uploading private clip '+(index+1)+' of '+pending.length+': '+file.name;
            const intent=await studioApi('/api/assets/upload-intents',{
                method:'POST',
                body:JSON.stringify({
                    project_id:project.cloudId,kind:'source_video',content_type:mime,
                    size_bytes:file.size,rights_confirmed:true
                })
            });
            const form=new FormData();
            Object.entries(intent.upload.fields||{}).forEach(([key,value])=>form.append(key,value));
            form.append('file',file,file.name);
            const response=await fetch(intent.upload.url,{method:'POST',body:form,credentials:'omit'});
            if(!response.ok)throw Error('Private source upload failed with HTTP '+response.status+'.');
            const verified=await studioApi('/api/assets/'+encodeURIComponent(intent.asset_id)+'/complete',{method:'POST'});
            item.cloudAssetId=verified.id;
            uploaded.push({id:verified.id,kind:verified.kind,fileName:file.name,mimeType:verified.mime_type,sizeBytes:verified.size_bytes});
        }
        project.sourceAssets=project.sourceAssets||[];
        project.sourceAssets.push(...uploaded);
        persist();
        const cloudSaved=await saveCloudProject();
        status.textContent=cloudSaved
            ?uploaded.length+' source clip(s) uploaded, verified and linked to this private project.'
            :'Source clips are uploaded and verified, but the project manifest update failed.';
        $('renderSourceRights').checked=false;
    }catch(error){
        status.textContent='Source upload failed: '+error.message;
    }finally{button.disabled=false;}
}
$('uploadVideoClipsCloud').onclick=uploadVideoClipsToCloud;

function renderSavedRenderSourceOptions(){
    const select=$('savedRenderSourceAsset');
    if(!select)return;
    const previous=select.value;
    select.replaceChildren();
    const assets=[
        ...(project.sourceAssets||[]),
        ...(project.generatedAssets||[])
    ].filter(item=>item.id&&['source_video','generated_video','render'].includes(item.kind));
    if(!assets.length){
        const option=document.createElement('option');
        option.value='';
        option.textContent='No saved video clips found in this project';
        select.append(option);
        return;
    }
    assets.forEach(item=>{
        const option=document.createElement('option');
        option.value=item.id;
        option.textContent=item.fileName||item.name||('Video '+item.id.slice(0,8));
        select.append(option);
    });
    if(assets.some(item=>item.id===previous))select.value=previous;
}
$('addSavedRenderSource').onclick=async()=>{
    const select=$('savedRenderSourceAsset');
    renderSavedRenderSourceOptions();
    const assetId=select.value;
    if(!assetId){
        $('renderUploadStatus').textContent='No saved video source is available in this cloud project.';
        return;
    }
    if(videoItems.some(item=>item.cloudAssetId===assetId)){
        $('renderUploadStatus').textContent='That saved clip is already in the render sequence.';
        return;
    }
    try{
        const signed=await studioApi('/api/assets/'+encodeURIComponent(assetId)+'/download');
        const asset=[...(project.sourceAssets||[]),...(project.generatedAssets||[])].find(item=>item.id===assetId);
        videoItems.push({
            name:asset?.fileName||asset?.name||'Saved project video',
            url:signed.url,
            duration:0,
            cloudAssetId:assetId
        });
        renderVideoTracks();
        $('renderUploadStatus').textContent='Saved private video clip added to the render sequence.';
    }catch(error){
        $('renderUploadStatus').textContent='Could not add saved clip: '+error.message;
    }
};

async function showDurableRenderResult(job){
    if(!job.result_asset_id)throw Error('Render completed without a persisted MP4 asset.');
    const download=await studioApi('/api/assets/'+encodeURIComponent(job.result_asset_id)+'/download');
    $('durableRenderDownload').href=download.url;
    $('durableRenderDownload').hidden=false;
    $('videoPreview').src=download.url;
    $('videoPreview').load();
    project.generatedAssets=project.generatedAssets||[];
    if(!project.generatedAssets.some(item=>item.id===job.result_asset_id)){
        project.generatedAssets.push({
            id:job.result_asset_id,kind:'render',fileName:'rebirth-video-export.mp4',
            mimeType:'video/mp4',provider:'ffmpeg',capability:'video_render'
        });
        persist();
        await saveCloudProject();
    }
    $('durableRenderStatus').textContent='MP4 rendered, validated and stored in your private project. Preview and download are ready.';
}

async function monitorDurableRender(jobId){
    activeDurableRenderJobId=jobId;
    $('cancelDurableRender').disabled=false;
    try{
        for(let attempt=0;attempt<1440;attempt++){
            const current=await studioApi('/api/jobs/'+encodeURIComponent(jobId));
            $('durableRenderStatus').textContent='Render '+current.state.toLowerCase()+
                (current.progress!==null&&current.progress!==undefined?' · '+Math.round(current.progress)+'%':'')+
                ' · Job '+current.id;
            if(current.state==='COMPLETED'){
                await showDurableRenderResult(current);
                await refreshDurableRenderHistory(false);
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED'){
                throw Error(current.error_message||('Render ended with state '+current.state+'.'));
            }
            await new Promise(resolve=>setTimeout(resolve,5000));
        }
        $('durableRenderStatus').textContent='Render is still running. Its job is saved in cloud history; use Refresh render history to reconnect.';
    }catch(error){
        $('durableRenderStatus').textContent='Render status: '+error.message;
    }finally{
        activeDurableRenderJobId=null;
        $('cancelDurableRender').disabled=true;
    }
}

async function startDurableRender(){
    const button=$('startDurableRender');
    if(!videoItems.length){
        $('durableRenderStatus').textContent='Import at least one video clip first.';
        return;
    }
    const missing=videoItems.filter(item=>!item.cloudAssetId);
    if(missing.length){
        $('durableRenderStatus').textContent='Upload and verify all selected clips in private project storage before rendering.';
        return;
    }
    const saved=await saveCloudProject();
    if(!saved||!project.cloudId){
        $('durableRenderStatus').textContent='Sign in and save this project before queuing a durable render.';
        return;
    }
    button.disabled=true;
    $('durableRenderDownload').hidden=true;
    try{
        const key=(window.crypto&&window.crypto.randomUUID)?window.crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        const job=await studioApi('/api/jobs/renders',{
            method:'POST',
            body:JSON.stringify({
                project_id:project.cloudId,
                asset_ids:videoItems.map(item=>item.cloudAssetId),
                idempotency_key:key
            })
        });
        $('durableRenderStatus').textContent='Render queued. The background FFmpeg worker will process your clips.';
        await monitorDurableRender(job.id);
    }catch(error){
        $('durableRenderStatus').textContent='Could not queue render: '+error.message;
    }finally{button.disabled=false;}
}
$('startDurableRender').onclick=startDurableRender;
$('renderVideo').onclick=startDurableRender;

$('cancelDurableRender').onclick=async()=>{
    if(!activeDurableRenderJobId)return;
    $('cancelDurableRender').disabled=true;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeDurableRenderJobId)+'/cancel',{method:'POST'});
        $('durableRenderStatus').textContent='Cancellation requested. Current state: '+result.state+'.';
    }catch(error){
        $('durableRenderStatus').textContent='Could not confirm cancellation: '+error.message;
        $('cancelDurableRender').disabled=false;
    }
};

async function refreshDurableRenderHistory(showMessage=true){
    try{
        const data=await studioApi('/api/jobs');
        const rows=(data.jobs||[]).filter(item=>item.provider==='ffmpeg'&&item.capability==='video_render');
        const latest=rows[0];
        if(!latest){
            if(showMessage)$('durableRenderStatus').textContent='No background render jobs exist for this account yet.';
            return;
        }
        if(latest.state==='COMPLETED'){
            await showDurableRenderResult(latest);
            $('durableRenderStatus').textContent='Latest saved render: completed · '+latest.id;
        }else if(['QUEUED','VALIDATING','RUNNING','POST_PROCESSING'].includes(latest.state)){
            $('durableRenderStatus').textContent='Reconnected to saved render '+latest.id+' · '+latest.state.toLowerCase()+'.';
            if(showMessage)monitorDurableRender(latest.id);
        }else{
            $('durableRenderStatus').textContent='Latest saved render: '+latest.state.toLowerCase()+
                (latest.error_message?' · '+latest.error_message:'')+' · '+latest.id;
        }
    }catch(error){
        if(showMessage)$('durableRenderStatus').textContent='Render history unavailable: '+error.message;
    }
}
$('restoreDurableRender').onclick=()=>refreshDurableRenderHistory(true);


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
            state.setAttribute('aria-label', item.capability.replaceAll('_',' ')+': '+state.textContent);
            if(item.state==='available') state.classList.add('status-ready');
            else if(['unsupported','missing_credentials','paid_generation_disabled','pricing_unconfigured','infrastructure_blocked','dependency_missing'].includes(item.state)) state.classList.add('status-blocked');
            if(item.billing_model==='free_local'){
                const local=document.createElement('small');
                local.className='capability-detail';
                local.textContent='Free · local';
                row.append(local);
            }else if(item.implementation_state==='unsupported'){
                const detail=document.createElement('small');
                detail.className='capability-detail';
                detail.textContent='No adapter installed';
                row.append(detail);
            }else if(item.state==='paid_generation_disabled'){
                const detail=document.createElement('small');
                detail.className='capability-detail';
                detail.textContent='Paid provider locked';
                row.append(detail);
            }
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
syncMasterControls();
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
    if(!response.ok){
        const detail=data.detail;
        const error=new Error(typeof detail==='string'?detail:JSON.stringify(detail||('Request failed ('+response.status+').')));
        error.status=response.status;error.detail=detail;throw error;
    }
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
        renderImageSourceOptions();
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
let activeImageVideoJobId=null;
let currentImageConsentPolicy=null;
let activeImageConsentId=null;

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
                project.generatedAssets=project.generatedAssets||[];
                project.generatedAssets.push({id:current.result_asset_id,kind:'generated_audio',fileName:file.name,mimeType:'audio/mpeg',sizeBytes:blob.size});
                updateGeneratedAudioButton();
                const manifestSaved=await saveCloudProject();
                $('openSpeechInEditor').hidden=false;
                status.textContent='MP3 retrieved and browser-decoded ('+duration.toFixed(1)+' seconds, '+blob.size+' bytes). '+(manifestSaved?'The asset is linked to this cloud project.':'The media asset is stored, but the project manifest link needs a retry.')+' Play the preview or open it in Audio Editor.';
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

function renderImageSourceOptions(){
    const select=$('imageVideoSourceAsset');if(!select)return;
    const previous=select.value;select.replaceChildren();
    const images=(project.sourceAssets||[]).filter(item=>item.id&&item.kind==='source_image');
    if(!images.length){const option=document.createElement('option');option.value='';option.textContent='Upload a JPEG or PNG image first';select.append(option);return;}
    images.forEach(item=>{const option=document.createElement('option');option.value=item.id;option.textContent=item.fileName||item.name||('Image '+item.id.slice(0,8));select.append(option);});
    select.value=images.some(item=>item.id===previous)?previous:images[0].id;
}
async function uploadImageToCloud(){
    const button=$('uploadImageCloud'),status=$('imageUploadStatus'),file=$('imageVideoFile').files[0];
    if(!file){status.textContent='Choose a JPEG or PNG image first.';return;}
    if(!$('imageVideoUploadRights').checked){status.textContent='Confirm your rights or permission to store this image.';return;}
    const mime=file.type.toLowerCase();
    if(!['image/jpeg','image/png'].includes(mime)){status.textContent='Only JPEG and PNG source images are accepted for this workflow.';return;}
    if(file.size>16*1024*1024){status.textContent='Choose an image no larger than 16 MiB for Runway.';return;}
    button.disabled=true;
    try{
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save a cloud project before uploading.');
        const intent=await studioApi('/api/assets/upload-intents',{method:'POST',body:JSON.stringify({
            project_id:project.cloudId,kind:'source_image',content_type:mime,size_bytes:file.size,rights_confirmed:true
        })});
        const form=new FormData();
        Object.entries(intent.upload.fields||{}).forEach(([key,value])=>form.append(key,value));
        form.append('file',file,file.name);
        const response=await fetch(intent.upload.url,{method:'POST',body:form,credentials:'omit'});
        if(!response.ok)throw Error('Private image upload failed with HTTP '+response.status+'.');
        const verified=await studioApi('/api/assets/'+encodeURIComponent(intent.asset_id)+'/complete',{method:'POST'});
        project.sourceAssets=project.sourceAssets||[];
        project.sourceAssets.push({id:verified.id,kind:'source_image',fileName:file.name,mimeType:verified.mime_type,sizeBytes:verified.size_bytes});
        renderImageSourceOptions();persist();
        if(!await saveCloudProject())throw Error('Image uploaded and verified, but project manifest update failed.');
        status.textContent='Image uploaded, verified and linked to private project storage. It has not been sent to Runway.';
        $('imageVideoUploadRights').checked=false;
    }catch(error){status.textContent='Image upload failed: '+error.message;}
    finally{button.disabled=false;}
}
$('uploadImageCloud').onclick=uploadImageToCloud;
$('imageVideoSourceAsset').addEventListener('change',()=>{currentImageConsentPolicy=null;activeImageConsentId=null;$('imageConsentDetails').hidden=true;$('revokeImageConsent').hidden=true;$('grantImageConsent').disabled=false;$('imageConsentStatus').textContent='Review the disclosure again for the selected source image.';});
$('loadImageConsentPolicy').onclick=async()=>{
    const assetId=$('imageVideoSourceAsset').value,status=$('imageConsentStatus');
    if(!assetId){status.textContent='Upload and select a verified source image first.';return;}
    try{
        const data=await studioApi('/api/assets/consent-policies?purpose=image_to_video');
        const policy=(data.providers||[])[0];
        if(!policy)throw Error(data.message||'No reviewed image-to-video provider is configured.');
        currentImageConsentPolicy=policy;
        $('imageConsentDisclosure').textContent=policy.consent_text;
        $('imageConsentDetails').hidden=false;
        $('imageConsentRights').checked=false;$('imageConsentAuthorize').checked=false;
        const existing=await studioApi('/api/assets/consents?asset_id='+encodeURIComponent(assetId));
        const active=(existing.consents||[]).find(x=>x.provider===policy.provider&&x.purpose==='image_to_video'&&!x.revoked_at);
        activeImageConsentId=active?.id||null;
        $('revokeImageConsent').hidden=!activeImageConsentId;
        status.textContent=active?'Active image-specific consent already exists for this asset.':'Review the disclosure and grant consent before any image is transferred.';
        $('grantImageConsent').disabled=!!active;
    }catch(error){currentImageConsentPolicy=null;$('imageConsentDetails').hidden=true;status.textContent='Image processing unavailable: '+error.message;}
};
$('grantImageConsent').onclick=async()=>{
    const policy=currentImageConsentPolicy,assetId=$('imageVideoSourceAsset').value,status=$('imageConsentStatus');
    if(!policy||!assetId)return;
    if(!$('imageConsentRights').checked||!$('imageConsentAuthorize').checked){status.textContent='Both rights confirmation and explicit provider authorization are required.';return;}
    const button=$('grantImageConsent');button.disabled=true;
    try{
        const result=await studioApi('/api/assets/consents',{method:'POST',body:JSON.stringify({
            asset_id:assetId,provider:policy.provider,purpose:policy.purpose,
            consent_text_version:policy.consent_text_version,rights_confirmed:true,authorize_external_processing:true
        })});
        activeImageConsentId=result.id;
        $('revokeImageConsent').hidden=false;
        status.textContent='Consent recorded for '+result.provider+', this exact source image and image-to-video purpose. No image has been transferred.';
    }catch(error){status.textContent='Consent was not recorded: '+error.message;button.disabled=false;}
};
$('revokeImageConsent').onclick=async()=>{
    if(!activeImageConsentId)return;
    try{
        await studioApi('/api/assets/consents/'+encodeURIComponent(activeImageConsentId)+'/revoke',{method:'POST'});
        activeImageConsentId=null;$('revokeImageConsent').hidden=true;$('grantImageConsent').disabled=false;
        $('imageConsentStatus').textContent='Image consent revoked. Future submissions for this exact image/provider/purpose will be denied.';
    }catch(error){$('imageConsentStatus').textContent='Consent revocation failed: '+error.message;}
};
async function generateImageVideo(){
    const button=$('generateImageVideo'),status=$('imageVideoStatus'),assetId=$('imageVideoSourceAsset').value;
    button.disabled=true;$('generatedVideoDownload').hidden=true;
    try{
        if(!assetId)throw Error('Upload and select a verified source image first.');
        if(!String($('imageVideoPrompt').value||'').trim())throw Error('Enter a motion prompt first.');
        const consent=await studioApi('/api/assets/consents?asset_id='+encodeURIComponent(assetId));
        if(!(consent.consents||[]).some(x=>x.provider==='runway'&&x.purpose==='image_to_video'&&!x.revoked_at))
            throw Error('Review the image disclosure and grant consent for this exact source image first.');
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before generation.');
        const request={project_id:project.cloudId,provider:'runway',capability:'image_to_video',payload:{
            source_asset_id:assetId,promptText:$('imageVideoPrompt').value.trim(),
            duration:Number($('imageVideoDuration').value),ratio:$('imageVideoRatio').value
        }};
        status.textContent='Checking Runway Gen-4 Turbo availability and calculating the estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const confirmation=[
            'Generate video from this image with Runway Gen-4 Turbo?',
            'Estimated cost: $'+estimate.estimated_cost_usd+' USD ('+estimate.details.credits+' credits)',
            'Duration: '+estimate.details.duration_seconds+' seconds',
            'Continue?'
        ].join(String.fromCharCode(10));
        if(!confirm(confirmation)){status.textContent='Cancelled before submission. No provider job was created.';return;}
        const key=(window.crypto&&window.crypto.randomUUID)?window.crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        const job=await studioApi('/api/jobs',{method:'POST',body:JSON.stringify({...request,confirm_cost:true,confirmed_cost_usd:estimate.estimated_cost_usd,idempotency_key:key})});
        activeImageVideoJobId=job.id;$('cancelImageVideo').disabled=false;await loadProviderJobs();
        status.textContent='Runway image-to-video job '+job.id+' is '+job.state+'.';
        for(let attempt=0;attempt<1440;attempt++){
            await new Promise(resolve=>setTimeout(resolve,5000));
            const current=await studioApi('/api/jobs/'+encodeURIComponent(job.id));
            status.textContent='Image-to-video job state: '+current.state+'.';
            if(current.state==='COMPLETED'){
                if(!current.result_asset_id)throw Error('Video completed without a persisted asset record.');
                const download=await studioApi('/api/assets/'+encodeURIComponent(current.result_asset_id)+'/download');
                $('generatedVideoPreview').src=download.url;$('generatedVideoPreview').load();
                $('generatedVideoDownload').href=download.url;$('generatedVideoDownload').hidden=false;
                $('generatedVideoDownload').textContent='Download generated MP4 (link expires in five minutes)';
                project.generatedAssets=project.generatedAssets||[];
                project.generatedAssets.push({id:current.result_asset_id,kind:'generated_video',provider:'runway',capability:'image_to_video'});
                persist();const cloudSaved=await saveCloudProject();
                status.textContent=cloudSaved?'Runway returned a generated video asset. Preview and short-lived download link are ready.':'Video generated; local manifest update failed.';
                await loadProviderJobs();return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED')throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){status.textContent='Image-to-video unavailable: '+error.message;}
    finally{activeImageVideoJobId=null;$('cancelImageVideo').disabled=true;button.disabled=false;}
}
$('generateImageVideo').onclick=generateImageVideo;
$('cancelImageVideo').onclick=async()=>{
    if(!activeImageVideoJobId)return;
    try{const result=await studioApi('/api/jobs/'+encodeURIComponent(activeImageVideoJobId)+'/cancel',{method:'POST'});$('imageVideoStatus').textContent='Cancellation state: '+result.state+'.';await loadProviderJobs();}
    catch(error){$('imageVideoStatus').textContent='Cancellation not confirmed: '+error.message;}
};
renderImageSourceOptions();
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
