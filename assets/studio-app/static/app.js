const $=id=>document.getElementById(id);

let project={name:'Untitled Project',created:new Date().toISOString(),tracks:[],lyrics:'',songTitle:''};
let takes=[],audioItems=[],videoItems=[],recorder=null,recordChunks=[],recordedBlob=null,recordedUrl=null,timerInt=null,seconds=0,activeAudio=null;

function nav(view){
    document.querySelectorAll('.view').forEach(x=>x.classList.toggle('active',x.id===view));
    document.querySelectorAll('.nav').forEach(x=>x.classList.toggle('active',x.dataset.view===view));
    if(view==='projects')renderProjectInfo();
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
    }catch(error){
        status.textContent='Not signed in. Cloud projects require an account.';
        $('cloudProjects').textContent='Sign in to view private cloud projects.';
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
        lastGeneratedAudioAssetId=(project.generatedAssets||[]).filter(x=>x.kind==='generated_audio').map(x=>x.id).pop()||null;
        $('openGeneratedAudioEditor').hidden=!lastGeneratedAudioAssetId;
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

async function openGeneratedAudioInEditor(){
    const id=lastGeneratedAudioAssetId||(project.generatedAssets||[]).filter(x=>x.kind==='generated_audio').map(x=>x.id).pop();
    if(!id){
        alert('No generated audio asset is available in this project.');
        return;
    }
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
        const file=new File([blob],'generated-song-'+Date.now()+'.mp3',{type:blob.type||'audio/mpeg'});
        const url=URL.createObjectURL(blob);
        project.cloudManifestOnly=false;
        audioItems.push({name:file.name,url,file,duration});
        renderTracks();
        persist();
        const nav=document.querySelector('.nav[data-view="audio"]');
        if(nav)nav.click();
        setStatus('saveState','Generated audio opened in Audio Editor; source asset remains in cloud storage');
    }catch(error){
        $('musicJobStatus').textContent='Could not open generated audio in the editor: '+error.message;
    }
}

$('openGeneratedAudioEditor').onclick=openGeneratedAudioInEditor;


function buildFullSongCompositionPlan(){
    const lyrics=String($('lyricsText').value||'').trim();
    if(!lyrics)throw Error('Add complete lyrics to the editor before generating a sung full song.');
    const heading=/\[(intro|verse\s*1|pre-chorus|chorus|verse\s*2|bridge|outro)\]/ig;
    const matches=[...lyrics.matchAll(heading)];
    const durationBySection={
        intro:15000,'verse 1':30000,'pre-chorus':15000,chorus:30000,
        'verse 2':30000,bridge:30000,outro:15000
    };
    const styles=[$('lyricGenre').value,'melodic singing','expressive lead vocals','clear intelligible lyrics','natural phrasing'];
    const chunks=[];
    if(!matches.length){
        chunks.push({text:lyrics,duration_ms:120000,positive_styles:styles,negative_styles:['spoken voiceover','speech synthesis']});
    }else{
        for(let index=0;index<matches.length;index++){
            const match=matches[index];
            const start=match.index+match[0].length;
            const end=index+1<matches.length?matches[index+1].index:lyrics.length;
            const sectionText=lyrics.slice(start,end).trim();
            if(!sectionText)continue;
            const section=match[1].toLowerCase().replace(/\s+/g,' ');
            chunks.push({
                text:sectionText,
                duration_ms:durationBySection[section]||30000,
                positive_styles:styles,
                negative_styles:['spoken voiceover','speech synthesis']
            });
        }
    }
    if(!chunks.length)throw Error('Lyrics need non-empty sections before full-song generation.');
    return {
        positive_global_styles:[$('lyricGenre').value,'coherent song arrangement','melodic vocal performance'],
        negative_global_styles:['spoken narration','text to speech'],
        chunks
    };
}

let activeMusicJobId=null;
let lastGeneratedAudioAssetId=null;

async function runMusicGeneration(capability){
    const instrumental=capability==='instrumental';
    const button=$(instrumental?'generateInstrumental':'generateFullSong');
    const other=$(instrumental?'generateFullSong':'generateInstrumental');
    const status=$('musicJobStatus');
    button.disabled=true;
    other.disabled=true;
    try{
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before music generation.');
        let payload;
        if(instrumental){
            payload={
                prompt:String($('instrumentalPrompt').value||'').trim(),
                music_length_ms:Number($('instrumentalDuration').value),
                model_id:'music_v2_5'
            };
        }else{
            payload={
                composition_plan:buildFullSongCompositionPlan(),
                model_id:'music_v2_5'
            };
        }
        const request={
            project_id:project.cloudId,
            provider:'elevenlabs',
            capability,
            payload
        };
        status.textContent='Checking ElevenLabs Music availability and calculating the configured plan estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm(
            'Generate '+(instrumental?'an instrumental':'a complete mixed song with sung vocals')+'?\nEstimated cost: 
let activeTextVideoJobId=null;

async function generateTextVideo(){
    const button=$('generateTextVideo');
    const status=$('textVideoStatus');
    button.disabled=true;
    $('generatedVideoDownload').hidden=true;
    try{
        if(!String($('textVideoPrompt').value||'').trim())throw Error('Enter a scene prompt first.');
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before video generation.');
        const request={
            project_id:project.cloudId,
            provider:'runway',
            capability:'text_to_video',
            payload:{
                promptText:$('textVideoPrompt').value.trim(),
                duration:Number($('textVideoDuration').value),
                resolution:$('textVideoResolution').value,
                ratio:$('textVideoRatio').value
            }
        };
        status.textContent='Checking Runway availability and calculating the current credit estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm(
            'Generate real Runway video?\nEstimated cost:     }catch(error){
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
    }catch(error){
        $('accountStatus').textContent='Sign out failed: '+error.message;
    }
};

$('saveCloudProject').onclick=saveCloudProject;

let activeAILyricsJobId=null;

async function generateAILyrics(){
    const button=$('generateAILyrics');
    const status=$('aiLyricsStatus');
    button.disabled=true;
    try{
        if(!project.cloudId){
            const saved=await saveCloudProject();
            if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before AI generation.');
        }else{
            const saved=await saveCloudProject();
            if(!saved)throw Error('Could not save the current project before generation.');
        }
        const request={
            project_id:project.cloudId,
            provider:'openai',
            capability:'lyrics',
            payload:{
                idea:$('lyricTheme').value,
                genre:$('lyricGenre').value,
                language:$('lyricLanguage').value,
                mood:'uplifting',
                vocal_direction:'melodic sung lead vocal, expressive phrasing, clear intelligible lyrics',
                tempo_bpm:100,
                key:'artist choice'
            }
        };
        status.textContent='Checking OpenAI provider health and calculating the current estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm(
            'Generate real AI lyrics using '+estimate.provider+'?\nEstimated cost: 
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
+estimate.estimated_cost_usd+' USD\nModel: '+(estimate.details.model||'configured model')+'\nThis estimate includes the configured safety margin.'
        );
        if(!approved){
            status.textContent='Generation cancelled before submission. No provider job was created.';
            return;
        }
        const idempotencyKey=(crypto&&crypto.randomUUID)?crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        status.textContent='Submitting the confirmed AI lyrics job…';
        const job=await studioApi('/api/jobs',{
            method:'POST',
            body:JSON.stringify({
                ...request,
                confirm_cost:true,
                confirmed_cost_usd:estimate.estimated_cost_usd,
                idempotency_key:idempotencyKey
            })
        });
        activeAILyricsJobId=job.id;
        $('cancelAILyrics').disabled=false;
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
                await saveCloudProject();
                status.textContent='Real AI lyrics generated and saved as a project revision.';
                setStatus('saveState','AI lyrics saved to cloud project');
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED'){
                throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
            }
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){
        status.textContent='AI lyrics unavailable: '+error.message;
    }finally{
        activeAILyricsJobId=null;
        $('cancelAILyrics').disabled=true;
        button.disabled=false;
    }
}

$('generateAILyrics').onclick=generateAILyrics;
$('cancelAILyrics').onclick=async()=>{
    if(!activeAILyricsJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeAILyricsJobId)+'/cancel',{method:'POST'});
        $('aiLyricsStatus').textContent='Cancellation state: '+result.state+'.';
    }catch(error){
        $('aiLyricsStatus').textContent='Cancellation not confirmed: '+error.message;
    }
};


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
+estimate.estimated_cost_usd+' USD ('+(estimate.details.credits||'')+' credits)\nDuration: '+estimate.details.duration_seconds+' seconds\nResolution: '+estimate.details.resolution+'\nContinue?'
        );
        if(!approved){
            status.textContent='Generation cancelled before submission. No provider job was created.';
            return;
        }
        const key=(crypto&&crypto.randomUUID)?crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        const job=await studioApi('/api/jobs',{
            method:'POST',
            body:JSON.stringify({...request,confirm_cost:true,confirmed_cost_usd:estimate.estimated_cost_usd,idempotency_key:key})
        });
        activeTextVideoJobId=job.id;
        $('cancelTextVideo').disabled=false;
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
                await saveCloudProject();
                status.textContent='Runway returned a video asset. Preview and short-lived download link are ready.';
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED'){
                throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
            }
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){
        status.textContent='Text-to-video unavailable: '+error.message;
    }finally{
        activeTextVideoJobId=null;
        $('cancelTextVideo').disabled=true;
        button.disabled=false;
    }
}

$('generateTextVideo').onclick=generateTextVideo;
$('cancelTextVideo').onclick=async()=>{
    if(!activeTextVideoJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeTextVideoJobId)+'/cancel',{method:'POST'});
        $('textVideoStatus').textContent='Cancellation state: '+result.state+'.';
    }catch(error){
        $('textVideoStatus').textContent='Cancellation not confirmed: '+error.message;
    }
};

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
    }catch(error){
        $('accountStatus').textContent='Sign out failed: '+error.message;
    }
};

$('saveCloudProject').onclick=saveCloudProject;

let activeAILyricsJobId=null;

async function generateAILyrics(){
    const button=$('generateAILyrics');
    const status=$('aiLyricsStatus');
    button.disabled=true;
    try{
        if(!project.cloudId){
            const saved=await saveCloudProject();
            if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before AI generation.');
        }else{
            const saved=await saveCloudProject();
            if(!saved)throw Error('Could not save the current project before generation.');
        }
        const request={
            project_id:project.cloudId,
            provider:'openai',
            capability:'lyrics',
            payload:{
                idea:$('lyricTheme').value,
                genre:$('lyricGenre').value,
                language:$('lyricLanguage').value,
                mood:'uplifting',
                vocal_direction:'melodic sung lead vocal, expressive phrasing, clear intelligible lyrics',
                tempo_bpm:100,
                key:'artist choice'
            }
        };
        status.textContent='Checking OpenAI provider health and calculating the current estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm(
            'Generate real AI lyrics using '+estimate.provider+'?\nEstimated cost: 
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
+estimate.estimated_cost_usd+' USD\nModel: '+(estimate.details.model||'configured model')+'\nThis estimate includes the configured safety margin.'
        );
        if(!approved){
            status.textContent='Generation cancelled before submission. No provider job was created.';
            return;
        }
        const idempotencyKey=(crypto&&crypto.randomUUID)?crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        status.textContent='Submitting the confirmed AI lyrics job…';
        const job=await studioApi('/api/jobs',{
            method:'POST',
            body:JSON.stringify({
                ...request,
                confirm_cost:true,
                confirmed_cost_usd:estimate.estimated_cost_usd,
                idempotency_key:idempotencyKey
            })
        });
        activeAILyricsJobId=job.id;
        $('cancelAILyrics').disabled=false;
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
                await saveCloudProject();
                status.textContent='Real AI lyrics generated and saved as a project revision.';
                setStatus('saveState','AI lyrics saved to cloud project');
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED'){
                throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
            }
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){
        status.textContent='AI lyrics unavailable: '+error.message;
    }finally{
        activeAILyricsJobId=null;
        $('cancelAILyrics').disabled=true;
        button.disabled=false;
    }
}

$('generateAILyrics').onclick=generateAILyrics;
$('cancelAILyrics').onclick=async()=>{
    if(!activeAILyricsJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeAILyricsJobId)+'/cancel',{method:'POST'});
        $('aiLyricsStatus').textContent='Cancellation state: '+result.state+'.';
    }catch(error){
        $('aiLyricsStatus').textContent='Cancellation not confirmed: '+error.message;
    }
};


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
+estimate.estimated_cost_usd+' USD\nDuration: '+estimate.details.duration_seconds+' seconds\nModel: '+estimate.details.model+'\nContinue?'
        );
        if(!approved){
            status.textContent='Generation cancelled before submission. No provider job was created.';
            return;
        }
        const key=(crypto&&crypto.randomUUID)?crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        const job=await studioApi('/api/jobs',{
            method:'POST',
            body:JSON.stringify({...request,confirm_cost:true,confirmed_cost_usd:estimate.estimated_cost_usd,idempotency_key:key})
        });
        activeMusicJobId=job.id;
        $('cancelMusicJob').disabled=false;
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
                project.generatedAssets.push({
                    id:current.result_asset_id,
                    kind:'generated_audio',
                    provider:'elevenlabs',
                    capability
                });
                lastGeneratedAudioAssetId=current.result_asset_id;
                $('openGeneratedAudioEditor').hidden=false;
                persist();
                await saveCloudProject();
                status.textContent=instrumental
                    ?'Real instrumental audio is ready for playback and download.'
                    :'Real full-song audio with sung vocals is ready. This is a mixed song, not separate stems.';
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED'){
                throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
            }
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){
        status.textContent='Music generation unavailable: '+error.message;
    }finally{
        activeMusicJobId=null;
        $('cancelMusicJob').disabled=true;
        button.disabled=false;
        other.disabled=false;
    }
}

$('generateInstrumental').onclick=()=>runMusicGeneration('instrumental');
$('generateFullSong').onclick=()=>runMusicGeneration('full_song');
$('cancelMusicJob').onclick=async()=>{
    if(!activeMusicJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeMusicJobId)+'/cancel',{method:'POST'});
        $('musicJobStatus').textContent='Cancellation state: '+result.state+'.';
    }catch(error){
        $('musicJobStatus').textContent='This provider call may not be interruptible after submission: '+error.message;
    }
};


let activeTextVideoJobId=null;

async function generateTextVideo(){
    const button=$('generateTextVideo');
    const status=$('textVideoStatus');
    button.disabled=true;
    $('generatedVideoDownload').hidden=true;
    try{
        if(!String($('textVideoPrompt').value||'').trim())throw Error('Enter a scene prompt first.');
        const saved=await saveCloudProject();
        if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before video generation.');
        const request={
            project_id:project.cloudId,
            provider:'runway',
            capability:'text_to_video',
            payload:{
                promptText:$('textVideoPrompt').value.trim(),
                duration:Number($('textVideoDuration').value),
                resolution:$('textVideoResolution').value,
                ratio:$('textVideoRatio').value
            }
        };
        status.textContent='Checking Runway availability and calculating the current credit estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm(
            'Generate real Runway video?\nEstimated cost:     }catch(error){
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
    }catch(error){
        $('accountStatus').textContent='Sign out failed: '+error.message;
    }
};

$('saveCloudProject').onclick=saveCloudProject;

let activeAILyricsJobId=null;

async function generateAILyrics(){
    const button=$('generateAILyrics');
    const status=$('aiLyricsStatus');
    button.disabled=true;
    try{
        if(!project.cloudId){
            const saved=await saveCloudProject();
            if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before AI generation.');
        }else{
            const saved=await saveCloudProject();
            if(!saved)throw Error('Could not save the current project before generation.');
        }
        const request={
            project_id:project.cloudId,
            provider:'openai',
            capability:'lyrics',
            payload:{
                idea:$('lyricTheme').value,
                genre:$('lyricGenre').value,
                language:$('lyricLanguage').value,
                mood:'uplifting',
                vocal_direction:'melodic sung lead vocal, expressive phrasing, clear intelligible lyrics',
                tempo_bpm:100,
                key:'artist choice'
            }
        };
        status.textContent='Checking OpenAI provider health and calculating the current estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm(
            'Generate real AI lyrics using '+estimate.provider+'?\nEstimated cost: 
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
+estimate.estimated_cost_usd+' USD\nModel: '+(estimate.details.model||'configured model')+'\nThis estimate includes the configured safety margin.'
        );
        if(!approved){
            status.textContent='Generation cancelled before submission. No provider job was created.';
            return;
        }
        const idempotencyKey=(crypto&&crypto.randomUUID)?crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        status.textContent='Submitting the confirmed AI lyrics job…';
        const job=await studioApi('/api/jobs',{
            method:'POST',
            body:JSON.stringify({
                ...request,
                confirm_cost:true,
                confirmed_cost_usd:estimate.estimated_cost_usd,
                idempotency_key:idempotencyKey
            })
        });
        activeAILyricsJobId=job.id;
        $('cancelAILyrics').disabled=false;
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
                await saveCloudProject();
                status.textContent='Real AI lyrics generated and saved as a project revision.';
                setStatus('saveState','AI lyrics saved to cloud project');
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED'){
                throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
            }
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){
        status.textContent='AI lyrics unavailable: '+error.message;
    }finally{
        activeAILyricsJobId=null;
        $('cancelAILyrics').disabled=true;
        button.disabled=false;
    }
}

$('generateAILyrics').onclick=generateAILyrics;
$('cancelAILyrics').onclick=async()=>{
    if(!activeAILyricsJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeAILyricsJobId)+'/cancel',{method:'POST'});
        $('aiLyricsStatus').textContent='Cancellation state: '+result.state+'.';
    }catch(error){
        $('aiLyricsStatus').textContent='Cancellation not confirmed: '+error.message;
    }
};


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
+estimate.estimated_cost_usd+' USD ('+(estimate.details.credits||'')+' credits)\nDuration: '+estimate.details.duration_seconds+' seconds\nResolution: '+estimate.details.resolution+'\nContinue?'
        );
        if(!approved){
            status.textContent='Generation cancelled before submission. No provider job was created.';
            return;
        }
        const key=(crypto&&crypto.randomUUID)?crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        const job=await studioApi('/api/jobs',{
            method:'POST',
            body:JSON.stringify({...request,confirm_cost:true,confirmed_cost_usd:estimate.estimated_cost_usd,idempotency_key:key})
        });
        activeTextVideoJobId=job.id;
        $('cancelTextVideo').disabled=false;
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
                await saveCloudProject();
                status.textContent='Runway returned a video asset. Preview and short-lived download link are ready.';
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED'){
                throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
            }
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){
        status.textContent='Text-to-video unavailable: '+error.message;
    }finally{
        activeTextVideoJobId=null;
        $('cancelTextVideo').disabled=true;
        button.disabled=false;
    }
}

$('generateTextVideo').onclick=generateTextVideo;
$('cancelTextVideo').onclick=async()=>{
    if(!activeTextVideoJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeTextVideoJobId)+'/cancel',{method:'POST'});
        $('textVideoStatus').textContent='Cancellation state: '+result.state+'.';
    }catch(error){
        $('textVideoStatus').textContent='Cancellation not confirmed: '+error.message;
    }
};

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
    }catch(error){
        $('accountStatus').textContent='Sign out failed: '+error.message;
    }
};

$('saveCloudProject').onclick=saveCloudProject;

let activeAILyricsJobId=null;

async function generateAILyrics(){
    const button=$('generateAILyrics');
    const status=$('aiLyricsStatus');
    button.disabled=true;
    try{
        if(!project.cloudId){
            const saved=await saveCloudProject();
            if(!saved||!project.cloudId)throw Error('Sign in and save this project to the cloud before AI generation.');
        }else{
            const saved=await saveCloudProject();
            if(!saved)throw Error('Could not save the current project before generation.');
        }
        const request={
            project_id:project.cloudId,
            provider:'openai',
            capability:'lyrics',
            payload:{
                idea:$('lyricTheme').value,
                genre:$('lyricGenre').value,
                language:$('lyricLanguage').value,
                mood:'uplifting',
                vocal_direction:'melodic sung lead vocal, expressive phrasing, clear intelligible lyrics',
                tempo_bpm:100,
                key:'artist choice'
            }
        };
        status.textContent='Checking OpenAI provider health and calculating the current estimate…';
        const estimate=await studioApi('/api/jobs/estimate',{method:'POST',body:JSON.stringify(request)});
        const approved=confirm(
            'Generate real AI lyrics using '+estimate.provider+'?\nEstimated cost: 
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
+estimate.estimated_cost_usd+' USD\nModel: '+(estimate.details.model||'configured model')+'\nThis estimate includes the configured safety margin.'
        );
        if(!approved){
            status.textContent='Generation cancelled before submission. No provider job was created.';
            return;
        }
        const idempotencyKey=(crypto&&crypto.randomUUID)?crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2);
        status.textContent='Submitting the confirmed AI lyrics job…';
        const job=await studioApi('/api/jobs',{
            method:'POST',
            body:JSON.stringify({
                ...request,
                confirm_cost:true,
                confirmed_cost_usd:estimate.estimated_cost_usd,
                idempotency_key:idempotencyKey
            })
        });
        activeAILyricsJobId=job.id;
        $('cancelAILyrics').disabled=false;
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
                await saveCloudProject();
                status.textContent='Real AI lyrics generated and saved as a project revision.';
                setStatus('saveState','AI lyrics saved to cloud project');
                return;
            }
            if(current.state==='FAILED'||current.state==='CANCELLED'){
                throw Error(current.error_message||('Provider job ended with state '+current.state+'.'));
            }
        }
        throw Error('Status polling reached the two-hour limit. The durable job remains available in cloud job history.');
    }catch(error){
        status.textContent='AI lyrics unavailable: '+error.message;
    }finally{
        activeAILyricsJobId=null;
        $('cancelAILyrics').disabled=true;
        button.disabled=false;
    }
}

$('generateAILyrics').onclick=generateAILyrics;
$('cancelAILyrics').onclick=async()=>{
    if(!activeAILyricsJobId)return;
    try{
        const result=await studioApi('/api/jobs/'+encodeURIComponent(activeAILyricsJobId)+'/cancel',{method:'POST'});
        $('aiLyricsStatus').textContent='Cancellation state: '+result.state+'.';
    }catch(error){
        $('aiLyricsStatus').textContent='Cancellation not confirmed: '+error.message;
    }
};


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
