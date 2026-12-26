const assert = require('node:assert/strict');
const { spawn, execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright');

function makeWav(seconds = 4, sampleRate = 44100) {
  const samples = Math.floor(seconds * sampleRate);
  const data = Buffer.alloc(samples * 2);
  for (let i = 0; i < samples; i++) {
    const envelope = Math.min(1, i / 3000, (samples - i) / 3000);
    const value = Math.round(Math.sin(2 * Math.PI * 440 * i / sampleRate) * 10000 * envelope);
    data.writeInt16LE(value, i * 2);
  }
  const header = Buffer.alloc(44);
  header.write('RIFF', 0); header.writeUInt32LE(36 + data.length, 4);
  header.write('WAVE', 8); header.write('fmt ', 12);
  header.writeUInt32LE(16, 16); header.writeUInt16LE(1, 20);
  header.writeUInt16LE(1, 22); header.writeUInt32LE(sampleRate, 24);
  header.writeUInt32LE(sampleRate * 2, 28); header.writeUInt16LE(2, 32);
  header.writeUInt16LE(16, 34); header.write('data', 36);
  header.writeUInt32LE(data.length, 40);
  return Buffer.concat([header, data]);
}

(async () => {
  const appDir = path.resolve(__dirname, '..');
  const server = spawn('python', ['-m', 'http.server', '8765', '--bind', '127.0.0.1'], {
    cwd: appDir, stdio: 'ignore'
  });
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'rebirth-visualizer-'));
  const output = path.join(tmp, 'visualizer.webm');
  const mixOutput = path.join(tmp, 'project-mix.wav');
  let browser;
  try {
    await new Promise((resolve, reject) => {
      const started = Date.now();
      const timer = setInterval(() => {
        if (Date.now() - started > 10000) { clearInterval(timer); reject(new Error('Static test server did not start')); }
        else {
          require('node:http').get('http://127.0.0.1:8765/', response => {
            response.resume(); clearInterval(timer); resolve();
          }).on('error', () => {});
        }
      }, 150);
    });

    browser = await chromium.launch({ headless: true, args: ['--autoplay-policy=no-user-gesture-required'] });
    const context = await browser.newContext({ acceptDownloads: true });
    const page = await context.newPage();
    const pageErrors = [];
    page.on('pageerror', error => pageErrors.push(error.message));
    await page.route('**/api/capabilities', route => route.fulfill({ json: { capabilities: [] } }));
    await page.route('**/api/auth/me', route => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
    await page.route('**/api/**', route => route.fulfill({ status: 401, json: { detail: 'Cloud services are not configured in this local browser test' } }));

    await page.goto('http://127.0.0.1:8765/', { waitUntil: 'networkidle' });
    await page.locator('#audioFiles').setInputFiles([
      { name: 'visualizer-test-tone.wav', mimeType: 'audio/wav', buffer: makeWav() },
      { name: 'mixer-test-tone.wav', mimeType: 'audio/wav', buffer: makeWav(4, 48000) }
    ]);
    // Audio Editor is hidden while the dashboard is active; wait for the
    // imported track to exist in the DOM, then navigate to the visible video view.
    await page.locator('#audioTracks .track').first().waitFor({ state: 'attached' });

    // Verify the Audio Editor uses one project clock for its tracks and
    // synchronizes word-level transcript seeking/highlighting with playback.
    await page.locator('[data-view="audio"]').click();
    assert(await page.locator('#audioTracks .audio-timeline-track').count() === 2,
      'Audio Editor did not retain both imported mixer tracks');
    const secondTrack = page.locator('#audioTracks .audio-timeline-track').nth(1);
    await secondTrack.getByRole('slider', { name: 'Gain for mixer-test-tone.wav' }).evaluate(input => { input.value = '0.4'; input.dispatchEvent(new Event('input', { bubbles: true })); });
    await secondTrack.getByRole('slider', { name: 'Pan for mixer-test-tone.wav' }).evaluate(input => { input.value = '0.6'; input.dispatchEvent(new Event('input', { bubbles: true })); });
    await secondTrack.getByRole('button', { name: 'Mute' }).click();
    const firstTrack = page.locator('#audioTracks .audio-timeline-track').first();
    await firstTrack.getByRole('button', { name: 'Solo' }).click();
    const mixerState = await page.evaluate(() => audioItems.map(item => ({
      gain: item.gain, pan: item.pan, muted: item.muted, solo: item.solo
    })));
    assert(mixerState[1].gain === 0.4 && mixerState[1].pan === 0.6 && mixerState[1].muted,
      `Per-track gain/pan/mute controls did not persist: ${JSON.stringify(mixerState)}`);
    assert(mixerState[0].solo, 'Solo control did not enable exclusive track monitoring');

    // Configure the per-track effects rack and verify it is connected to the
    // live Web Audio graph before exercising the offline render path.
    await firstTrack.getByRole('slider', { name: 'Bass for visualizer-test-tone.wav' }).evaluate(input => { input.value = '3'; input.dispatchEvent(new Event('input', { bubbles: true })); });
    await firstTrack.getByRole('slider', { name: 'Mid for visualizer-test-tone.wav' }).evaluate(input => { input.value = '-2'; input.dispatchEvent(new Event('input', { bubbles: true })); });
    await firstTrack.getByRole('slider', { name: 'Treble for visualizer-test-tone.wav' }).evaluate(input => { input.value = '1.5'; input.dispatchEvent(new Event('input', { bubbles: true })); });
    await firstTrack.getByRole('slider', { name: 'Reverb for visualizer-test-tone.wav' }).evaluate(input => { input.value = '0.15'; input.dispatchEvent(new Event('input', { bubbles: true })); });
    await firstTrack.getByRole('slider', { name: 'Delay for visualizer-test-tone.wav' }).evaluate(input => { input.value = '0.1'; input.dispatchEvent(new Event('input', { bubbles: true })); });
    await firstTrack.getByRole('checkbox', { name: 'Compressor for visualizer-test-tone.wav' }).check();
    const effectState = await page.evaluate(() => {
      const item = audioItems[0];
      return {
        bass: item.effects?.low.gain.value, mid: item.effects?.mid.gain.value,
        treble: item.effects?.high.gain.value, compressor: item.effects?.compressor.ratio.value,
        reverb: item.effects?.reverbWet.gain.value, delay: item.effects?.delayWet.gain.value,
        connected: !!item.effects?.envelope && !!item.panNode
      };
    });
    assert(effectState.bass === 3 && effectState.mid === -2 && effectState.treble === 1.5,
      `Three-band EQ controls were not applied: ${JSON.stringify(effectState)}`);
    assert(effectState.compressor === 3 && Math.abs(effectState.reverb - 0.15) < 0.001 && Math.abs(effectState.delay - 0.1) < 0.001 && effectState.connected,
      `Compressor/reverb/delay effects rack was not connected: ${JSON.stringify(effectState)}`);

    // Export a real offline mixdown and inspect the PCM WAV artifact.
    const mixDownloadPromise = page.waitForEvent('download');
    await page.locator('#exportWav').click();
    const mixDownload = await mixDownloadPromise;
    await mixDownload.saveAs(mixOutput);
    assert(fs.statSync(mixOutput).size > 100000, 'Rendered project mix WAV is unexpectedly small');
    const mixProbe = JSON.parse(execFileSync('ffprobe', [
      '-v', 'error', '-show_entries', 'stream=codec_name,channels,sample_rate,bits_per_sample,duration',
      '-of', 'json', mixOutput
    ], { encoding: 'utf8' }));
    const mixStream = (mixProbe.streams || [])[0];
    assert(mixStream && mixStream.codec_name === 'pcm_s16le', 'Mix export is not 16-bit PCM WAV');
    assert(Number(mixStream.channels) === 2 && Number(mixStream.sample_rate) === 44100,
      'Mix export must be stereo 44.1 kHz');
    assert(Number(mixStream.duration) >= 6.1 && Number(mixStream.duration) <= 6.3,
      `Expected the 2.2-second reverb/delay tail to be rendered; got ${mixStream.duration}`);
    const mixPcm = execFileSync('ffmpeg', ['-v','error','-i',mixOutput,'-f','s16le','-ac','2','-ar','44100','pipe:1'], { maxBuffer: 8 * 1024 * 1024 });
    assert(mixPcm.length > 100000, 'Mixdown decoded to too few PCM bytes');
    let mixPeak=0;for(let i=0;i+1<mixPcm.length;i+=2)mixPeak=Math.max(mixPeak,Math.abs(mixPcm.readInt16LE(i)));
    assert(mixPeak>100,'Rendered mixdown is silent');
    assert(mixPeak>=28000&&mixPeak<=30000, `Default sample-peak normalization did not reach the −1 dBFS target: ${mixPeak}`);

    // Track role tagging, volume/pan automation and category WAV export.
    await firstTrack.getByLabel('Track type for visualizer-test-tone.wav').selectOption('vocal');
    await secondTrack.getByLabel('Track type for mixer-test-tone.wav').selectOption('instrumental');
    const automationTime = firstTrack.getByLabel('Automation time for visualizer-test-tone.wav');
    const automationGain = firstTrack.getByLabel('Automation volume for visualizer-test-tone.wav');
    const automationPan = firstTrack.getByLabel('Automation pan for visualizer-test-tone.wav');
    await automationTime.fill('0.5');
    await automationGain.fill('50');
    await automationPan.fill('-50');
    await firstTrack.getByRole('button', { name: 'Add automation point' }).click();
    const automationState = await page.evaluate(() => ({
      role: audioItems[0].role,
      points: audioItems[0].automation
    }));
    assert(automationState.role === 'vocal' && automationState.points.length === 1 &&
      automationState.points[0].gain === 0.5 && automationState.points[0].pan === -0.5,
      `Track automation did not persist: ${JSON.stringify(automationState)}`);
    const vocalExportPromise = page.waitForEvent('download');
    await page.locator('#exportVocalWav').click();
    const vocalExport = await vocalExportPromise;
    const vocalOutput = path.join(tmp, 'rebirth-vocals.wav');
    await vocalExport.saveAs(vocalOutput);
    assert(fs.statSync(vocalOutput).size > 100000, 'Vocal category export is unexpectedly small');
    const vocalProbe = JSON.parse(execFileSync('ffprobe', [
      '-v', 'error', '-show_entries', 'stream=codec_name,channels,sample_rate',
      '-of', 'json', vocalOutput
    ], { encoding: 'utf8' }));
    const vocalStream = (vocalProbe.streams || [])[0];
    assert(vocalStream && vocalStream.codec_name === 'pcm_s16le' &&
      Number(vocalStream.channels) === 2 && Number(vocalStream.sample_rate) === 44100,
      'Vocal category export is not stereo 44.1 kHz PCM WAV');


    await page.evaluate(() => {
      activeTranscript = { words: [
        { text: 'timeline', start: 0.35, end: 1.4 },
        { text: 'sync', start: 1.5, end: 2.0 }
      ] };
      renderTranscriptWords(activeTranscript.words);
    });
    await page.locator('.transcript-word-seek').first().click();
    const seekValue = await page.locator('#timelineScrubber').inputValue();
    assert(Math.abs(Number(seekValue) - 0.35) < 0.05, `Transcript word did not seek the timeline: ${seekValue}`);
    await page.locator('#masterGain').evaluate(el => { el.value = '3'; el.dispatchEvent(new Event('input', { bubbles: true })); });
    await page.locator('#masterLimiterCeiling').selectOption('-2');
    await page.locator('#masterLimiter').check();
    await page.locator('#playAll').click();
    await page.waitForFunction(() => projectPlayback.playing === true, null, { timeout: 5000 });
    await page.evaluate(async () => { if (projectAudioContext && projectAudioContext.state !== 'running') await projectAudioContext.resume(); });
    await page.waitForFunction(() => Number(document.querySelector('#timelineScrubber')?.value || 0) > 0.45, null, { timeout: 10000 });
    const graphState = await page.evaluate(() => audioItems.map(item => ({
      hasGain: !!item.gainNode, hasPan: !!item.panNode,
      effectiveGain: item.gainNode?.gain.value
    })));
    assert(graphState.every(track => track.hasGain),
      `Audio tracks were not routed through individual gain nodes: ${JSON.stringify(graphState)}`);
    assert(graphState[1].effectiveGain < 0.001,
      `Muted/non-solo track was not silenced: ${JSON.stringify(graphState)}`);
    const liveMaster = await page.evaluate(() => ({
      gain: projectMasterBus?.input.gain.value,
      limiterThreshold: projectMasterBus?.limiter.threshold.value,
      limiterRatio: projectMasterBus?.limiter.ratio.value,
      settings: {
        gain: project.masterGainDb,
        enabled: project.masterLimiterEnabled,
        ceiling: project.masterLimiterCeilingDb
      }
    }));
    assert(Math.abs(liveMaster.gain - Math.pow(10, 3 / 20)) < 0.002 &&
      liveMaster.limiterThreshold === -2 && liveMaster.limiterRatio === 20 &&
      liveMaster.settings.gain === 3 && liveMaster.settings.enabled === true &&
      liveMaster.settings.ceiling === -2,
      `Master output controls were not applied to the live bus: ${JSON.stringify(liveMaster)}`);

    const playbackPosition = Number(await page.locator('#timelineScrubber').inputValue());
    assert(playbackPosition > 0.45, `Timeline clock did not advance during playback: ${playbackPosition}`);
    assert(await page.locator('.transcript-word.active-word').count() === 1,
      'Transcript did not highlight the word active at the current playback position');
    await page.locator('#playAll').click();

    // Verify non-destructive trim, fades and split-at-playhead editing.
    const sourceBeforeEdit = await page.evaluate(() => audioItems[0].file.size);
    const clip = page.locator('#audioTracks .audio-timeline-track').first();
    const setNumeric = async (name, value) => {
      const input = page.getByRole('spinbutton', { name });
      await input.fill(String(value));
      await input.dispatchEvent('change');
    };
    await setNumeric('Trim start for visualizer-test-tone.wav', 0.25);
    await setNumeric('Trim end for visualizer-test-tone.wav', 3.75);
    await setNumeric('Fade in for visualizer-test-tone.wav', 0.5);
    await setNumeric('Fade out for visualizer-test-tone.wav', 0.5);
    await page.evaluate(() => { stopProjectPlayback(); seekProjectTime(1.5); });
    assert(Math.abs(Number(await page.locator('#timelineScrubber').inputValue()) - 1.5) < 0.001,
      'Test playhead did not settle at the deterministic split position');
    await page.getByRole('button', { name: 'Split visualizer-test-tone.wav at playhead' }).click();
    const editState = await page.evaluate(() => audioItems.map(item => ({
      name: item.name, trimStart: item.trimStart, trimEnd: item.trimEnd,
      duration: item.duration, fadeIn: item.fadeIn, fadeOut: item.fadeOut,
      startOffset: item.startOffset
    })));
    assert(editState.length === 3, `Split should create a third clip: ${JSON.stringify(editState)}`);
    assert(Math.abs(editState[0].trimStart - 0.25) < 0.001 &&
      Math.abs(editState[0].trimEnd - 1.75) < 0.001 &&
      Math.abs(editState[0].fadeIn - 0.5) < 0.001,
      `First split segment did not preserve trim/fade-in: ${JSON.stringify(editState[0])}`);
    assert(Math.abs(editState[1].trimStart - 1.75) < 0.001 &&
      Math.abs(editState[1].trimEnd - 3.75) < 0.001 &&
      Math.abs(editState[1].startOffset - 1.5) < 0.001,
      `Second split segment has incorrect source/timeline bounds: ${JSON.stringify(editState[1])}`);
    assert(await page.evaluate(() => audioItems[0].file.size) === sourceBeforeEdit,
      'Non-destructive edits modified the original source file');


    await page.locator('[data-view="video"]').click();
    await page.locator('#visualizerAudio').evaluate(audio => new Promise((resolve, reject) => {
      if (Number.isFinite(audio.duration) && audio.duration > 3) return resolve();
      audio.addEventListener('loadedmetadata', resolve, { once: true });
      audio.addEventListener('error', () => reject(new Error('Generated WAV could not be decoded by the browser')), { once: true });
    }));
    const sourceDuration = await page.locator('#visualizerAudio').evaluate(audio => audio.duration);
    assert(sourceDuration > 3.5 && sourceDuration < 4.5, `Unexpected source duration: ${sourceDuration}`);

    await page.locator('#startAudioVisualizer').click();
    await page.getByText('Recording real-time audio-reactive video locally…').waitFor({ timeout: 10000 });
    // Wait for the source media clock, not an arbitrary wall-clock delay. CI
    // can be CPU-throttled; a fixed sleep can stop MediaRecorder before the
    // audio element has actually advanced, yielding a valid but too-short clip.
    await page.waitForFunction(() => {
      const audio = document.querySelector('#visualizerAudio');
      return audio && Number.isFinite(audio.currentTime) && audio.currentTime >= 1.5;
    }, null, { timeout: 15000 });
    // Allow the recorder to flush a few additional video frames after the
    // source-clock threshold before stopping the capture.
    await page.waitForTimeout(250);
    await page.locator('#stopAudioVisualizer').click();
    await page.getByText(/Visualizer video recorded as WebM/).waitFor({ timeout: 10000 });

    // Verify Chromium itself can decode and play the recorded WebM preview.
    const preview = page.locator('#videoPreview');
    await preview.evaluate(video => new Promise((resolve, reject) => {
      if (video.readyState >= 1) return resolve();
      video.addEventListener('loadedmetadata', resolve, { once: true });
      video.addEventListener('error', () => reject(new Error('Browser could not decode the recorded WebM preview')), { once: true });
    }));
    const browserPlaybackSeconds = await preview.evaluate(async video => {
      await video.play();
      await new Promise(resolve => setTimeout(resolve, 500));
      const currentTime = video.currentTime;
      video.pause();
      return currentTime;
    });
    assert(browserPlaybackSeconds > 0.2, `Browser preview did not advance during playback: ${browserPlaybackSeconds}`);

    const downloadPromise = page.waitForEvent('download');
    await page.locator('#downloadAudioVisualizer').click();
    const download = await downloadPromise;
    await download.saveAs(output);
    assert(fs.statSync(output).size > 5000, 'Recorded WebM is unexpectedly small');

    // MediaRecorder WebM is commonly emitted as a live/streaming WebM without
    // a Segment Duration element. ffprobe may therefore report format.duration
    // as N/A even though the media decodes correctly. Measure decoded PCM and
    // decoded video frames instead of trusting container duration metadata.
    const probe = JSON.parse(execFileSync('ffprobe', [
      '-v', 'error', '-count_frames',
      '-show_entries', 'stream=codec_type,codec_name,nb_read_frames,r_frame_rate,avg_frame_rate,duration',
      '-of', 'json', output
    ], { encoding: 'utf8' }));
    const streams = probe.streams || [];
    const audioStream = streams.find(stream => stream.codec_type === 'audio');
    const videoStream = streams.find(stream => stream.codec_type === 'video');
    assert(audioStream, 'WebM is missing its audio stream');
    assert(videoStream, 'WebM is missing its video stream');
    const pcm = execFileSync('ffmpeg', [
      '-v', 'error', '-i', output, '-map', '0:a:0', '-f', 's16le', '-ac', '1', '-ar', '16000', 'pipe:1'
    ]);
    assert(pcm.length > 16000, 'Recorded audio stream decoded to too few PCM samples');
    let squareSum = 0;
    let peak = 0;
    for (let i = 0; i + 1 < pcm.length; i += 2) {
      const sample = pcm.readInt16LE(i);
      squareSum += sample * sample;
      peak = Math.max(peak, Math.abs(sample));
    }
    const sampleCount = pcm.length / 2;
    const rms = Math.sqrt(squareSum / sampleCount);
    const audioDuration = sampleCount / 16000;
    assert(rms > 100, `Recorded audio is effectively silent (RMS: ${rms.toFixed(2)})`);
    assert(peak < 32760, `Recorded audio is clipping (peak: ${peak})`);
    assert(audioDuration >= 1.0 && audioDuration <= 3.5, `Unexpected decoded audio duration: ${audioDuration}`);
    // MediaRecorder WebM often omits per-frame presentation timestamps in
    // ffprobe's frame view. Decode the video stream through FFmpeg's null
    // muxer and read its progress frame counter instead of trusting timestamps.
    const decodeProgress = execFileSync('ffmpeg', [
      '-v', 'error', '-i', output, '-map', '0:v:0',
      '-progress', 'pipe:1', '-nostats', '-f', 'null', '-'
    ], { encoding: 'utf8' });
    const progressLines = decodeProgress.split('\n');
    const decodedFrames = progressLines.filter(line => line.startsWith('frame='))
      .map(line => Number(line.slice(6))).filter(Number.isFinite).at(-1) || 0;
    assert(decodedFrames >= 10, `Recorded video decoded to too few frames: ${decodedFrames}`);
    // Chromium's WebM stream can advertise a nominal frame rate that differs
    // from the actual capture cadence. Use FFmpeg's decoded media timestamp,
    // not frameCount / nominalFPS, to measure the real video duration.
    const timestampLine = progressLines.filter(line => line.startsWith('out_time_us=')).at(-1);
    const videoDuration = timestampLine ? Number(timestampLine.slice('out_time_us='.length)) / 1_000_000 : 0;
    assert(videoDuration > 0, 'FFmpeg did not report a decoded video presentation timestamp');
    assert(videoDuration >= 1.0 && videoDuration <= 3.5, `Unexpected decoded video duration: ${videoDuration}`);
    assert(Math.abs(videoDuration - audioDuration) <= 1.0,
      `Audio/video duration drift exceeds tolerance (audio ${audioDuration.toFixed(2)}s, video ${videoDuration.toFixed(2)}s)`);

    const timelineText = await page.locator('#videoTracks').innerText();
    assert(timelineText.includes('visualizer'), 'Recorded clip was not added to the Video Editor timeline');
    assert.deepEqual(pageErrors, [], `Browser runtime errors: ${pageErrors.join('; ')}`);

    console.log(JSON.stringify({
      result: 'PASS', sourceDurationSeconds: sourceDuration,
      decodedAudioDurationSeconds: audioDuration, decodedVideoDurationSeconds: videoDuration,
      audioRms: Number(rms.toFixed(2)), audioPeak: peak, browserPlaybackSeconds, fileBytes: fs.statSync(output).size, mixWavBytes: fs.statSync(mixOutput).size, mixPeak,
      streams: streams.map(stream => stream.codec_type + ':' + stream.codec_name),
      timeline: 'clip added', browserRuntimeErrors: pageErrors.length
    }, null, 2));
  } finally {
    if (browser) await browser.close();
    server.kill('SIGTERM');
    fs.rmSync(tmp, { recursive: true, force: true });
  }
})().catch(error => { console.error(error); process.exit(1); });
