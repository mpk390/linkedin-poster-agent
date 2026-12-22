const $ = (id) => document.getElementById(id);
const urlInput = $('whipUrl');
const preview = $('preview');
let captureStream = null;
let peer = null;
let whipResource = null;
let startedAt = 0;
let timerHandle = null;
let busy = false;

const toast = (message) => {
  const el = $('toast'); el.textContent = message; el.classList.add('show');
  clearTimeout(toast.hideTimer); toast.hideTimer = setTimeout(() => el.classList.remove('show'), 3600);
};

function setState(active, text) {
  $('statusPill').classList.toggle('on', active);
  $('statusText').textContent = text;
  $('previewStage').classList.toggle('streaming', active);
  $('liveBadge').classList.toggle('show', active);
  $('previewLabel').textContent = active ? 'ON AIR' : 'PREVIEW';
}

function renderTimer() {
  const elapsed = Math.max(0, Math.floor((Date.now() - startedAt) / 1000));
  const hh = String(Math.floor(elapsed / 3600)).padStart(2, '0');
  const mm = String(Math.floor((elapsed % 3600) / 60)).padStart(2, '0');
  const ss = String(elapsed % 60).padStart(2, '0');
  $('timer').textContent = `${hh}:${mm}:${ss}`;
}

async function chooseTab() {
  if (!navigator.mediaDevices?.getDisplayMedia) {
    toast('Tab capture needs Chrome on HTTPS or localhost.'); return false;
  }
  try {
    const stream = await navigator.mediaDevices.getDisplayMedia({
      video: { frameRate: { ideal: 30, max: 60 } },
      audio: $('audioToggle').checked,
      preferCurrentTab: true,
      selfBrowserSurface: 'include',
      surfaceSwitching: 'include'
    });
    if (!stream.getVideoTracks().length) { stream.getTracks().forEach(t => t.stop()); toast('Chrome did not provide a video track.'); return false; }
    if (!$('audioToggle').checked) stream.getAudioTracks().forEach(t => { stream.removeTrack(t); t.stop(); });
    if (captureStream) captureStream.getTracks().forEach(t => t.stop());
    captureStream = stream;
    preview.srcObject = stream;
    preview.classList.add('visible');
    $('emptyPreview').classList.add('hidden');
    const track = stream.getVideoTracks()[0];
    const label = track.label || 'Chrome tab';
    $('sourceTitle').textContent = label.length > 33 ? `${label.slice(0, 30)}…` : label;
    $('sourceSub').textContent = stream.getAudioTracks().length ? 'Tab video and audio ready' : 'Tab video ready · no audio track';
    $('sourceBadge').textContent = 'Tab selected';
    track.addEventListener('ended', () => { if (peer) stopStream('Tab sharing ended.'); else clearCapture(); }, { once: true });
    return true;
  } catch (error) {
    if (error?.name !== 'NotAllowedError' && error?.name !== 'AbortError') toast(error.message || 'Could not capture this tab.');
    else if (error.name === 'NotAllowedError') toast('Choose a tab in Chrome to continue.');
    return false;
  }
}

function clearCapture() {
  if (captureStream) captureStream.getTracks().forEach(t => t.stop());
  captureStream = null; preview.srcObject = null; preview.classList.remove('visible'); $('emptyPreview').classList.remove('hidden');
  $('sourceTitle').textContent = 'No source selected'; $('sourceSub').textContent = 'Your selected tab will appear here'; $('sourceBadge').textContent = 'No tab selected';
}

function waitIceGathering(pc) {
  return new Promise((resolve, reject) => {
    if (pc.iceGatheringState === 'complete') return resolve();
    const timeout = setTimeout(() => reject(new Error('Network setup timed out. Check your connection and try again.')), 15000);
    pc.addEventListener('icegatheringstatechange', () => {
      if (pc.iceGatheringState === 'complete') { clearTimeout(timeout); resolve(); }
    });
  });
}

function validateWhipUrl(value) {
  let parsed;
  try { parsed = new URL(value); } catch { throw new Error('Paste the WHIP Stream URL from your Restream event.'); }
  if (parsed.protocol !== 'https:') throw new Error('Restream WHIP URL must use HTTPS.');
  if (parsed.username || parsed.password || parsed.search || parsed.hash) throw new Error('Use the plain WHIP URL without credentials or extra query data.');
  return parsed.href;
}

async function runStream() {
  if (busy || peer) return;
  let endpoint;
  try { endpoint = validateWhipUrl(urlInput.value.trim()); }
  catch (error) { toast(error.message); urlInput.focus(); return; }
  busy = true; $('runBtn').disabled = true; $('runLabel').textContent = 'Preparing…';
  try {
    if (!captureStream) {
      const ok = await chooseTab(); if (!ok) return;
    }
    if (!captureStream || !captureStream.getVideoTracks().some(t => t.readyState === 'live')) throw new Error('Choose a live tab before starting.');
    const pc = new RTCPeerConnection({ bundlePolicy: 'max-bundle' });
    peer = pc;
    for (const track of captureStream.getTracks()) pc.addTrack(track, captureStream);
    pc.addEventListener('connectionstatechange', () => {
      if (peer !== pc) return;
      if (pc.connectionState === 'failed' || pc.connectionState === 'disconnected') toast('Connection to Restream was interrupted.');
    });
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    await waitIceGathering(pc);
    $('runLabel').textContent = 'Connecting…';
    const response = await fetch(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/sdp', 'Accept': 'application/sdp' },
      body: pc.localDescription.sdp
    });
    if (!response.ok) {
      const detail = (await response.text().catch(() => '')).slice(0, 220);
      throw new Error(`Restream rejected the WHIP connection (${response.status}). ${detail || 'Check the URL and ensure this event is ready.'}`);
    }
    const answer = await response.text();
    await pc.setRemoteDescription({ type: 'answer', sdp: answer });
    const resourceLocation = response.headers.get('Location');
    whipResource = resourceLocation ? new URL(resourceLocation, endpoint).href : null;
    setState(true, 'Connected to Restream'); $('runBtn').classList.add('hidden'); $('stopBtn').classList.remove('hidden');
    startedAt = Date.now(); renderTimer(); timerHandle = setInterval(renderTimer, 1000);
    toast('Stream connected to Restream. Check the event preview to confirm it is live.');
    pc.addEventListener('connectionstatechange', () => {
      if (peer === pc && pc.connectionState === 'failed') stopStream('Stream connection failed.');
    });
  } catch (error) {
    if (peer) { try { peer.close(); } catch {} peer = null; }
    whipResource = null;
    toast(error.message || 'Could not start the stream.');
  } finally {
    busy = false; $('runBtn').disabled = false; $('runLabel').textContent = 'Run stream';
  }
}

async function stopStream(message = 'Stream stopped.') {
  const activePeer = peer; peer = null;
  if (timerHandle) clearInterval(timerHandle); timerHandle = null; $('timer').textContent = '00:00:00';
  if (activePeer) { try { activePeer.close(); } catch {} }
  if (whipResource) {
    try { await fetch(whipResource, { method: 'DELETE' }); } catch { /* Closing WebRTC is the local fallback. */ }
  }
  whipResource = null;
  if (captureStream) captureStream.getTracks().forEach(t => t.stop());
  captureStream = null; preview.srcObject = null; preview.classList.remove('visible'); $('emptyPreview').classList.remove('hidden');
  $('sourceTitle').textContent = 'No source selected'; $('sourceSub').textContent = 'Your selected tab will appear here'; $('sourceBadge').textContent = 'No tab selected';
  setState(false, 'Not streaming'); $('runBtn').classList.remove('hidden'); $('stopBtn').classList.add('hidden');
  toast(message);
}

function openGuide() { $('guideDialog').showModal(); }
$('chooseBtn').addEventListener('click', chooseTab);
$('changeSource').addEventListener('click', async () => { if (peer) return toast('Stop the stream before changing the shared tab.'); await chooseTab(); });
$('runBtn').addEventListener('click', runStream);
$('stopBtn').addEventListener('click', () => stopStream());
$('clearUrl').addEventListener('click', () => { urlInput.value = ''; $('clearUrl').classList.remove('show'); urlInput.focus(); });
urlInput.addEventListener('input', () => $('clearUrl').classList.toggle('show', !!urlInput.value));
$('audioToggle').addEventListener('change', () => { if (captureStream) toast('Audio option applies the next time you choose a tab.'); });
$('guideNav').addEventListener('click', openGuide); $('guideTop').addEventListener('click', openGuide); $('guideBottom').addEventListener('click', openGuide);
$('closeGuide').addEventListener('click', () => $('guideDialog').close());
$('guideDialog').addEventListener('click', (event) => { if (event.target === $('guideDialog')) $('guideDialog').close(); });
window.addEventListener('beforeunload', () => { if (peer) peer.close(); if (captureStream) captureStream.getTracks().forEach(t => t.stop()); });
