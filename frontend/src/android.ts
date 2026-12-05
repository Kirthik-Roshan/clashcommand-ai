import { useCallback, useEffect, useRef, useState } from 'react';
import { api, getError } from './api';

type AndroidDevice = { serial: string; state: 'device' | 'unauthorized' | 'offline'; name: string };
type DeviceList = { devices: AndroidDevice[]; error: string | null; scout_configured: boolean; live_configured: boolean };
export type MobileView = {
  id: string; auto: boolean; ocr: boolean; error: string | null; phase: string; screen: string;
  frame: number | null; auto_snapshot: number | null; stable: boolean; quality: boolean; duplicate: boolean;
  transport: 'video' | 'snapshots'; notice: string | null;
  width: number | null; height: number | null; coverage: 'confirmation_required' | 'unknown';
};
export type Inventory = { troops: Record<string, number>; spells: Record<string, number>; player_town_hall?: number };
type Caption = { id: number; text: string; latency: number | null };
export type SamplingMode = 'adaptive' | 'fixed';

type Usage = { actual: Record<string, number>; estimated: number; estimated_visual: number;
  requests: number; turns: number; latency_ms: number | null; cost: number | null };
export type ResourceTelemetry = { type: 'resources'; mode: SamplingMode; operating: 'cloud' | 'local-only';
  reason: string | null; fps: number; captured: number; transmitted: number; skipped: number;
  baseline: number; adaptive: number; reduction: number | null; budget: number | null; used: number;
  limiter: string; rate_events: number; usage: Usage; rest: Record<string, Usage> };

type CoachMessage =
  | { type: 'recovery'; recovery: import('./BattleMemory').RecoveryView }
  | ResourceTelemetry
  | { type: 'status'; phase: string; message: string }
  | { type: 'error'; message: string }
  | { type: 'caption'; text: string; latency_ms: number | null }
  | { type: 'turn_complete' | 'interrupted' };

const mobile = '/mobile';
const sessionRoot = (id: string) => `${mobile}/sessions/${encodeURIComponent(id)}`;
export const mirrorUrl = (id: string) => '/api/v1' + sessionRoot(id) + '/video';

export async function loadScoutImage(id: string, frame: number, signal: AbortSignal) {
  const response = await fetch('/api/v1' + sessionRoot(id) + '/scout-image/' + frame, { signal, cache: 'no-store' });
  if (!response.ok) throw new Error('Could not load the automatic Scout screenshot. Capture the live preview to try again.');
  return response.blob();
}

export function useAndroid() {
  const [devices, setDevices] = useState<AndroidDevice[]>([]);
  const [session, setSession] = useState<MobileView>();
  const [scanning, setScanning] = useState(false);
  const [changing, setChanging] = useState(false);
  const [error, setError] = useState('');
  const [deviceIssue, setDeviceIssue] = useState('');
  const [liveConfigured, setLiveConfigured] = useState(false);
  const current = useRef<MobileView | undefined>(undefined);
  const settingsRevision = useRef(0);
  const updatingSettings = useRef(false);
  const connected = useRef(true);
  const sessionId = session?.id;

  const refreshDevices = useCallback(async () => {
    setScanning(true);
    try {
      const response = await api<DeviceList>(mobile + '/devices');
      if (!connected.current) return;
      setDevices(response.devices);
      setDeviceIssue(response.error || (response.devices.length ? '' : 'No Android device found. Unlock the phone, enable USB debugging, and use a data cable.'));
      setLiveConfigured(response.live_configured);
    } catch (failure) {
      if (connected.current) {
        setDevices([]);
        setDeviceIssue(getError(failure));
      }
    } finally { if (connected.current) setScanning(false); }
  }, []);

  useEffect(() => {
    connected.current = true;
    void refreshDevices();
    const release = () => {
      const id = current.current?.id;
      if (id) void fetch('/api/v1' + sessionRoot(id), { method: 'DELETE', keepalive: true }).catch(() => {});
    };
    window.addEventListener('pagehide', release);
    return () => {
      connected.current = false;
      window.removeEventListener('pagehide', release);
      release();
    };
  }, [refreshDevices]);

  useEffect(() => {
    if (!sessionId) return;
    const controller = new AbortController();
    let timer: number;
    async function poll() {
      const revision = settingsRevision.current;
      try {
        const state = await api<MobileView>(sessionRoot(sessionId!), 'GET', undefined, controller.signal);
        if (controller.signal.aborted || current.current?.id !== sessionId) return;
        if (!updatingSettings.current && revision === settingsRevision.current) {
          current.current = state;
          setSession(state);
          if (state.phase === 'DISCONNECTED') return;
        }
      } catch (failure) {
        if (!controller.signal.aborted) setError(getError(failure));
      }
      if (!controller.signal.aborted) timer = window.setTimeout(() => void poll(), 450);
    }
    timer = window.setTimeout(() => void poll(), 450);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [sessionId]);

  async function change(task: () => Promise<void>) {
    setChanging(true); setError('');
    try { await task(); }
    catch (failure) { setError(getError(failure)); }
    finally { setChanging(false); }
  }

  function connect(serial: string) {
    return change(async () => {
      const state = await api<MobileView>(mobile + '/sessions', 'POST', { serial });
      if (!connected.current) {
        await api(sessionRoot(state.id), 'DELETE');
        return;
      }
      current.current = state;
      setSession(state);
    });
  }

  function disconnect() {
    return change(async () => {
      const previous = current.current;
      if (!previous) return;
      await api(sessionRoot(previous.id), 'DELETE');
      current.current = undefined;
      setSession(undefined);
    });
  }

  function setScouting(automatic: boolean, manualScout = false) {
    return change(async () => {
      const previous = current.current;
      if (!previous) return;
      settingsRevision.current += 1;
      updatingSettings.current = true;
      setSession({ ...previous, auto: automatic });
      try {
        const state = await api<MobileView>(sessionRoot(previous.id) + '/scouting', 'PATCH', {
          automatic, manual_scout: manualScout,
        });
        if (current.current?.id === previous.id) { current.current = state; setSession(state); }
      } catch (failure) {
        if (current.current?.id === previous.id) setSession(previous);
        throw failure;
      } finally { updatingSettings.current = false; }
    });
  }

  async function capture(inventory: Inventory, options: { reanalyze: boolean; analyze: boolean }) {
    const state = current.current;
    if (!state) throw new Error('Connect Android first.');
    const response = await fetch('/api/v1' + sessionRoot(state.id) + '/capture', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        frame: state.frame, inventory, confirm_coverage: true,
        reanalyze: options.reanalyze, analyze: options.analyze,
      }),
      signal: AbortSignal.timeout(15000),
    });
    if (!response.ok) {
      const { detail } = await response.json().catch(() => ({}));
      throw new Error(detail?.message || 'Could not capture the Android frame.');
    }
    return { file: await response.blob(), runId: response.headers.get('X-Clash-Run') ?? undefined };
  }

  return { devices, session, scanning, changing, error, deviceIssue, liveConfigured, refreshDevices, connect, disconnect, setScouting, capture };
}

export function useLiveCoach(session: MobileView | undefined) {
  const [status, setStatus] = useState<'idle' | 'connecting' | 'active'>('idle');
  const [phase, setPhase] = useState('');
  const [recovery, setRecovery] = useState<import('./BattleMemory').RecoveryView>();
  const [resources, setResources] = useState<ResourceTelemetry>();
  const [samplingMode, setSamplingMode] = useState<SamplingMode>('adaptive');
  const [captions, setCaptions] = useState<Caption[]>([]);
  const [error, setError] = useState('');
  const context = useRef<AudioContext | undefined>(undefined);
  const cursor = useRef(0);
  const audioNodes = useRef<Set<AudioBufferSourceNode>>(new Set());
  const ws = useRef<WebSocket | undefined>(undefined);
  const muted = useRef(false);
  const turn = useRef(0);
  const serial = useRef(0);
  const sessionId = session?.id;
  const disconnected = session?.phase === 'DISCONNECTED';

  const clearAudio = useCallback(() => {
    for (const node of audioNodes.current) {
      try { node.stop(); } catch { /* The buffer may have already ended. */ }
    }
    audioNodes.current.clear();
    cursor.current = 0;
  }, []);

  const stop = useCallback(() => {
    ws.current?.close();
    ws.current = undefined;
    clearAudio();
    void context.current?.close();
    context.current = undefined;
    setStatus('idle');
    setPhase('');
  }, [clearAudio]);

  useEffect(() => { setResources(undefined); setRecovery(undefined); return stop; }, [sessionId, stop]);
  useEffect(() => { if (disconnected) stop(); }, [disconnected, stop]);

  function play(frame: ArrayBuffer) {
    const output = context.current;
    if (!output || muted.current || frame.byteLength < 2) return;
    const pcm = new DataView(frame);
    const buffer = output.createBuffer(1, Math.floor(frame.byteLength / 2), 24000);
    const values = buffer.getChannelData(0);
    for (let i = 0; i < values.length; i += 1) values[i] = pcm.getInt16(i * 2, true) / 32768;
    if (cursor.current - output.currentTime > 2.5) clearAudio();
    const node = output.createBufferSource();
    node.buffer = buffer;
    node.connect(output.destination);
    const time = Math.max(output.currentTime + .035, cursor.current);
    node.start(time);
    audioNodes.current.add(node);
    node.onended = () => { audioNodes.current.delete(node); };
    cursor.current = time + buffer.duration;
  }

  function start(runId?: string, strategyIndex = 0) {
    if (!sessionId || ws.current) return;
    setResources(undefined); setRecovery(undefined); setError(''); setCaptions([]); setPhase(''); setStatus('connecting');
    turn.current = ++serial.current;
    if ('AudioContext' in window) {
      context.current = new AudioContext();
      void context.current.resume().catch(() => {});
    }
    const path = '/api/v1' + sessionRoot(sessionId) + '/coach';
    const url = new URL(path, location.href);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    if (runId) url.searchParams.set('run_id', runId);
    if (strategyIndex) url.searchParams.set('strategy_index', String(strategyIndex));
    url.searchParams.set('mode', samplingMode);
    const socket = new WebSocket(url);
    socket.binaryType = 'arraybuffer';
    ws.current = socket;
    socket.onmessage = (event: MessageEvent<string | ArrayBuffer>) => {
      if (ws.current !== socket) return;
      if (event.data instanceof ArrayBuffer) { play(event.data); return; }
      const message = JSON.parse(event.data) as CoachMessage;
      if (message.type === 'recovery') setRecovery(message.recovery);
      if (message.type === 'resources') setResources(message);
      if (message.type === 'error') setError(message.message);
      if (message.type === 'interrupted') clearAudio();
      if (message.type === 'status') {
        setPhase(message.phase);
        if (message.phase === 'BATTLE_ACTIVE' || message.phase === 'WAITING_FOR_BATTLE') setStatus('active');
      }
      if (message.type === 'turn_complete') turn.current = ++serial.current;
      if (message.type === 'caption') {
        const id = turn.current;
        setCaptions((recent) => {
          const last = recent.at(-1);
          return last?.id === id
            ? [...recent.slice(0, -1), { ...last, text: last.text + message.text }]
            : [...recent, { id, text: message.text, latency: message.latency_ms }].slice(-12);
        });
      }
    };
    socket.onerror = () => { if (ws.current === socket) setError('The live coaching connection could not be established.'); };
    socket.onclose = () => {
      if (ws.current !== socket) return;
      ws.current = undefined;
      setStatus('idle');
      const output = context.current;
      context.current = undefined;
      if (output) {
        const remaining = Math.max(0, cursor.current - output.currentTime);
        window.setTimeout(() => { void output.close(); }, Math.min(remaining, 3) * 1000);
      }
    };
  }

  return { status, phase, captions, error, start, stop, resources, recovery, samplingMode, setSamplingMode, mute: (value: boolean) => { muted.current = value; if (value) clearAudio(); } };
}
