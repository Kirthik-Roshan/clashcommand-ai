import { useEffect, useRef, useState } from 'react';
import { Aperture, Film, MonitorUp, ScanLine, Volume2 } from 'lucide-react';
import { api, clock, getError, ms } from './api';
import { Badge, Empty, ErrorNote, Panel } from './ui';

type Source = { kind: 'replay'; url: string; name: string } | { kind: 'capture'; stream: MediaStream };
type Reading = { time: number; movement: number; processing: number; sample: number };
const width = 80;
const height = 45;
const threshold = 0.13;

function pixelsChanged(previous: Uint8ClampedArray, current: Uint8ClampedArray) {
  let changed = 0;
  for (let i = 0; i < current.length; i += 4) {
    const distance = Math.abs(current[i] - previous[i]) + Math.abs(current[i + 1] - previous[i + 1]) + Math.abs(current[i + 2] - previous[i + 2]);
    if (distance >= 75) changed += 1;
  }
  return changed / (width * height);
}

export function BattleMonitor({ profile, runId }: { profile: string; runId?: string }) {
  const [source, setSource] = useState<Source>();
  const [error, setError] = useState('');
  const [reading, setReading] = useState<Reading>();
  const [alerts, setAlerts] = useState<Reading[]>([]);
  const [rate, setRate] = useState(4);
  const [voice, setVoice] = useState(false);
  const [capturePending, setCapturePending] = useState(false);
  const [outcome, setOutcome] = useState('');
  const [synthetic, setSynthetic] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);
  const mounted = useRef(false);
  const video = useRef<HTMLVideoElement>(null);
  const speech = useRef(voice);
  useEffect(() => { speech.current = voice; }, [voice]);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    const player = video.current;
    if (!player || !source) return;
    if (source.kind === 'capture') {
      player.srcObject = source.stream;
      void player.play().catch(() => setError('Use the video playback control to start the shared window.'));
    } else { player.src = source.url; player.load(); }
    return () => {
      player.pause();
      player.srcObject = null;
      player.removeAttribute('src');
      player.load();
      if (source.kind === 'capture') source.stream.getTracks().forEach((track) => track.stop());
      else URL.revokeObjectURL(source.url);
      if (speech.current) window.speechSynthesis?.cancel();
    };
  }, [source]);

  useEffect(() => {
    const player = video.current;
    if (!player || !source) return;
    const canvas = document.createElement('canvas');
    canvas.width = width; canvas.height = height;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    if (!ctx || !('requestVideoFrameCallback' in player)) {
      setError('Frame sampling needs a current desktop browser. Playback remains available.'); return;
    }
    let lastFrame: Uint8ClampedArray | undefined;
    let lastSample = -Infinity;
    let lastAlert = -Infinity;
    let sample = 0;
    let frame = 0;
    const reset = () => { lastFrame = undefined; lastSample = -Infinity; lastAlert = -Infinity; };
    player.addEventListener('seeking', reset);
    const onFrame: VideoFrameRequestCallback = (now, meta) => {
      if (now - lastSample >= 1000 / rate && player.videoWidth > 0 && !player.seeking) {
        const start = performance.now();
        ctx.drawImage(player, 0, 0, width, height);
        const current = ctx.getImageData(0, 0, width, height).data;
        const movement = lastFrame ? pixelsChanged(lastFrame, current) : 0;
        lastFrame = current;
        lastSample = now;
        const data = { time: meta.mediaTime, movement, processing: performance.now() - start, sample: ++sample };
        setReading(data);
        if (movement >= threshold && now - lastAlert >= 1000) {
          lastAlert = now;
          setAlerts((previous) => [data, ...previous].slice(0, 20));
          if (speech.current && window.speechSynthesis) {
            window.speechSynthesis.cancel();
            window.speechSynthesis.speak(new SpeechSynthesisUtterance('Significant frame change. Review the footage.'));
          }
        }
      }
      frame = player.requestVideoFrameCallback(onFrame);
    };
    frame = player.requestVideoFrameCallback(onFrame);
    return () => { player.cancelVideoFrameCallback(frame); player.removeEventListener('seeking', reset); };
  }, [source, rate]);

  const startSource = (value?: Source) => {
    setError(''); setReading(undefined); setAlerts([]); setSaved(false); setOutcome(''); setSynthetic(false); setSource(value);
  };

  async function saveReview() {
    setSaving(true); setError('');
    try {
      await api('/battle-memory/' + encodeURIComponent(profile) + '/replays', 'POST',
        { run_id: runId, outcome: outcome || null, synthetic });
      setSaved(true);
    } catch (error) { setError(getError(error)); }
    finally { setSaving(false); }
  }

  async function capture() {
    setCapturePending(true); setError('');
    try {
      if (!navigator.mediaDevices?.getDisplayMedia) throw new Error('Window sharing is unavailable in this browser.');
      const stream = await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: { ideal: 10, max: 15 } }, audio: false });
      if (!mounted.current) { stream.getTracks().forEach((track) => track.stop()); return; }
      stream.getVideoTracks()[0]?.addEventListener('ended', () => {
        setSource((value) => value?.kind === 'capture' && value.stream === stream ? undefined : value);
      }, { once: true });
      startSource({ kind: 'capture', stream });
    } catch (failure) { if (mounted.current) setError(getError(failure)); }
    finally { if (mounted.current) setCapturePending(false); }
  }

  return <div className="two-col">
    <Panel title="Gameplay viewport" caption="Video stays in this browser." icon={<Film/>}
      actions={<Badge tone="blue">{source?.kind === 'capture' ? 'Read-only capture' : source?.kind === 'replay' ? 'Local replay' : 'No source'}</Badge>}>
      <div className="video-frame">{source ? <video ref={video} controls playsInline muted aria-label="Gameplay playback" onError={() => setError('The browser could not decode this video. Try MP4 with H.264 or WebM.')}/>
        : <div><Film size={40}/><p>Open a recording or share a scrcpy window.</p></div>}</div>
      <div className="toolbar">
        <label className="button file-button"><Film size={16}/> Open recording<input type="file" aria-label="Gameplay recording" accept="video/mp4,video/webm,.mp4,.webm" disabled={capturePending}
          onChange={(event) => {
            const file = event.currentTarget.files?.[0]; event.currentTarget.value = '';
            if (!file) return;
            if (!file.size || file.size > 500 * 1024 * 1024 || !/\.(mp4|webm)$/i.test(file.name)) { setError('Choose an MP4 or WebM file up to 500 MiB.'); return; }
            startSource({ kind: 'replay', url: URL.createObjectURL(file), name: file.name });
          }}/></label>
        <button className="button" onClick={() => void capture()} disabled={capturePending}><MonitorUp size={16}/> {capturePending ? 'Waiting for selection…' : 'Share capture window'}</button>
        {source && <button className="button" onClick={() => startSource()} disabled={capturePending}>Close source</button>}
      </div>
      {source?.kind === 'replay' && <div className="stack">
        <p className="small muted">{source.name}</p>
        <label>Observed outcome <select value={outcome} onChange={(event) => setOutcome(event.target.value)} disabled={saved || saving}>
          <option value="">Unknown</option><option>Victory</option><option>Defeat</option><option>Draw</option>
        </select></label>
        <label className="check"><input type="checkbox" checked={synthetic} disabled={saved || saving}
          onChange={(event) => setSynthetic(event.target.checked)}/> Synthetic recording</label>
        <button className="button" onClick={() => void saveReview()} disabled={!reading || saved || saving}>
          {saved ? 'Review saved' : saving ? 'Saving?' : 'Save replay review'}
        </button>
      </div>}
      {error && <ErrorNote message={error}/>}
    </Panel>
    <Panel title="Frame observations" icon={<ScanLine/>} actions={<Badge tone={reading ? 'success' : 'neutral'}>{reading && source ? 'Samples received' : 'Idle'}</Badge>}>
      <dl className="stats two">
        <div><dt>Frame change</dt><dd>{reading && source ? `${Math.round(reading.movement * 100)}%` : '—'}</dd></div>
        <div><dt>Processing</dt><dd>{reading && source ? ms(reading.processing) : '—'}</dd></div>
        <div><dt>Hero / abilities</dt><dd>Unknown</dd></div><div><dt>Spells / traps</dt><dd>Unknown</dd></div>
      </dl>
      <div className="stack"><label>Sample rate<select value={rate} onChange={(event) => setRate(Number(event.target.value))}>
        <option value="2">2 frames / sec</option><option value="4">4 frames / sec</option><option value="8">8 frames / sec</option>
      </select></label>
        {'speechSynthesis' in window && <label className="check"><Volume2 size={16}/><input type="checkbox" checked={voice} onChange={(event) => setVoice(event.target.checked)}/> Voice alerts</label>}
      </div>
    </Panel>
    <Panel title="Tactical advisories" icon={<Aperture/>} caption="Significant visual changes are flagged for review.">
      {alerts.length && source ? <ol className="review-list" aria-live="polite">{alerts.map((event, index) => <li className="warning" key={index}>
        <b>{clock(event.time)} · Significant frame change</b><span>{Math.round(event.movement * 100)}% changed pixels. Review this point in the footage.</span>
      </li>)}</ol> : <Empty>Play the source to begin sampling. Alerts appear when frame changes cross the threshold.</Empty>}
    </Panel>
  </div>;
}
