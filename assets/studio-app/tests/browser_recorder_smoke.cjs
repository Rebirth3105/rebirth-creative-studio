const assert = require('node:assert/strict');
const { spawn, execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright');

(async () => {
  const appDir = path.resolve(__dirname, '..');
  const server = spawn('python', ['-m', 'http.server', '8766', '--bind', '127.0.0.1'], {
    cwd: appDir, stdio: 'ignore'
  });
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'rebirth-recorder-'));
  const output = path.join(tmp, 'human-vocal-take.webm');
  let browser;
  try {
    await new Promise((resolve, reject) => {
      const started = Date.now();
      const timer = setInterval(() => {
        if (Date.now() - started > 10000) {
          clearInterval(timer);
          reject(new Error('Recorder test server did not start'));
          return;
        }
        require('node:http').get('http://127.0.0.1:8766/', response => {
          response.resume();
          clearInterval(timer);
          resolve();
        }).on('error', () => {});
      }, 150);
    });

    browser = await chromium.launch({
      headless: true,
      args: [
        '--use-fake-device-for-media-stream',
        '--use-fake-ui-for-media-stream',
        '--autoplay-policy=no-user-gesture-required'
      ]
    });
    const context = await browser.newContext({ acceptDownloads: true });
    await context.grantPermissions(['microphone'], { origin: 'http://127.0.0.1:8766' });
    const page = await context.newPage();
    const pageErrors = [];
    page.on('pageerror', error => pageErrors.push(error.message));
    await page.route('**/api/capabilities', route => route.fulfill({ json: { capabilities: [] } }));
    await page.route('**/api/auth/me', route => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
    await page.route('**/api/**', route => route.fulfill({ status: 401, json: { detail: 'Cloud services are not configured in this local browser test' } }));
    await page.goto('http://127.0.0.1:8766/', { waitUntil: 'networkidle' });

    await page.locator('[data-view="vocal"]').click();
    await page.locator('#recordBtn').click();
    await page.waitForFunction(() => document.querySelector('#micStatus')?.textContent.includes('Recording from your real microphone'), null, { timeout: 10000 });
    await page.waitForTimeout(1200);
    await page.locator('#pauseRecordBtn').click();
    await page.waitForFunction(() => document.querySelector('#pauseRecordBtn')?.textContent.includes('Resume'), null, { timeout: 5000 });
    await page.waitForTimeout(300);
    await page.locator('#pauseRecordBtn').click();
    await page.waitForFunction(() => document.querySelector('#pauseRecordBtn')?.textContent.includes('Pause'), null, { timeout: 5000 });
    await page.waitForTimeout(900);
    await page.locator('#stopBtn').click();
    await page.locator('#takes audio').waitFor({ state: 'attached', timeout: 10000 });

    const takeState = await page.evaluate(() => ({
      size: recordedBlob?.size || 0,
      type: recordedBlob?.type || '',
      count: takes.length,
      status: document.querySelector('#micStatus')?.textContent || ''
    }));
    assert(takeState.size > 5000, `Microphone recording is empty or too small: ${JSON.stringify(takeState)}`);
    assert(takeState.count === 1, `Expected one saved take: ${JSON.stringify(takeState)}`);
    assert(/captured successfully/i.test(takeState.status), `Recorder did not report success: ${takeState.status}`);

    const audio = page.locator('#takes audio').first();
    await audio.evaluate(element => Promise.race([
      new Promise((resolve, reject) => {
        if (element.readyState >= 1 && Number.isFinite(element.duration)) return resolve();
        element.addEventListener('loadedmetadata', resolve, { once: true });
        element.addEventListener('error', () => reject(new Error('Recorded take could not be decoded for playback')), { once: true });
      }),
      new Promise((_, reject) => setTimeout(() => reject(new Error('Timed out loading recorded take playback metadata')), 7000))
    ]));
    const duration = await audio.evaluate(element => element.duration);
    assert(duration >= 1.5 && duration <= 5, `Unexpected recorded take duration: ${duration}`);

    const downloadPromise = page.waitForEvent('download');
    await page.locator('#takes button', { hasText: 'Download' }).first().click();
    const download = await downloadPromise;
    await download.saveAs(output);
    assert(fs.statSync(output).size > 5000, 'Downloaded human vocal take is unexpectedly small');
    const probe = JSON.parse(execFileSync('ffprobe', [
      '-v', 'error', '-show_entries', 'stream=codec_type,codec_name,sample_rate,channels',
      '-of', 'json', output
    ], { encoding: 'utf8' }));
    const stream = (probe.streams || []).find(item => item.codec_type === 'audio');
    assert(stream, 'Downloaded take does not contain an audio stream');
    assert(['opus', 'aac'].includes(stream.codec_name), `Unexpected microphone recording codec: ${stream.codec_name}`);
    assert.deepEqual(pageErrors, [], `Browser runtime errors: ${pageErrors.join('; ')}`);

    console.log(JSON.stringify({
      result: 'PASS',
      microphone: 'Chromium fake audio input (real getUserMedia + MediaRecorder APIs)',
      pauseResume: 'PASS',
      playbackDurationSeconds: duration,
      fileBytes: fs.statSync(output).size,
      codec: stream.codec_name,
      browserRuntimeErrors: pageErrors.length
    }, null, 2));
  } finally {
    if (browser) await browser.close();
    server.kill('SIGTERM');
    fs.rmSync(tmp, { recursive: true, force: true });
  }
})().catch(error => { console.error(error); process.exit(1); });
