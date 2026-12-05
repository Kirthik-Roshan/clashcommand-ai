import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Activity, Castle, ChartNoAxesColumnIncreasing, ClipboardList, Crosshair, Crown, FlaskConical, Gamepad2, House, LayoutDashboard, Play, Shield, Swords } from 'lucide-react';
import '@fontsource-variable/inter';
import '@fontsource-variable/bricolage-grotesque';
import './styles.css';
import { api, followRun, getError, reference, terminal, type Run, type RunKind, type Snapshot, type Village, type VillagePlanningInput } from './api';
import { AgentFlow, AgentRoster, Badge, Empty, ErrorNote, Panel, RunList, Timeline } from './ui';
import { BattleMemory } from './BattleMemory';
import { WarRoom, type ScoutSource } from './WarRoom';
import { VillagePlanner } from './Village';
import { SimulationLab, useSimulation } from './Simulation';
import { BattleMonitor } from './Monitor';
import { loadScoutImage, useAndroid, type Inventory } from './android';

const nav = {
  attack: { label: 'War Room', description: 'Scout an enemy base, plan the attack, and get real-time guidance.', icon: Swords },
  village: { label: 'Village', description: 'Plan resource use and keep your heroes ready for war.', icon: Castle },
  activity: { label: 'Operations Log', description: 'Review proposals, Critic decisions, and agent timings.', icon: ClipboardList },
  monitor: { label: 'Replay', description: 'Review recorded footage and inspect significant frame changes.', icon: Play },
  memory: { label: 'Battle Intelligence', description: 'Review battle evidence, recoveries, and feedback.', icon: ChartNoAxesColumnIncreasing },
  simulation: { label: 'Simulation', description: 'Rehearse decisions in a synthetic battlefield.', icon: Gamepad2 },
};
type Page = keyof typeof nav;

function route(): Page {
  const value = location.hash.replace(/^#\/?/, '');
  return Object.hasOwn(nav, value) ? value as Page : 'attack';
}

function App() {
  const [page, setPage] = useState(route);
  const [online, setOnline] = useState<boolean | null>(null);
  const [provider, setProvider] = useState<boolean | null>(null);
  const [fixture, setFixture] = useState<Village>();
  const [plannedVillage, setPlannedVillage] = useState<Village>();
  const [recent, setRecent] = useState<Run[]>([]);
  const [battle, setBattle] = useState<Snapshot>();
  const [village, setVillage] = useState<Snapshot>();
  const [source, setSource] = useState<ScoutSource>();
  const currentImage = useRef<string | undefined>(undefined);
  const lastAutoImage = useRef('');
  const [scoutImageError, setScoutImageError] = useState('');
  const [busyKind, setBusyKind] = useState<RunKind>();
  const [watchError, setWatchError] = useState<{ kind: RunKind; message: string }>();
  const [retryRun, setRetryRun] = useState<{id: string; kind: RunKind}>();
  const [history, setHistory] = useState<Snapshot>();
  const [historyBusy, setHistoryBusy] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [historyTarget, setHistoryTarget] = useState<Run>();
  const [filter, setFilter] = useState('all');
  const lock = useRef(false);
  const watch = useRef<AbortController | undefined>(undefined);
  const focus = useRef<HTMLHeadingElement>(null);
  const workspace = useRef<HTMLElement>(null);
  const historyWatch = useRef<AbortController | undefined>(undefined);
  const simulator = useSimulation();
  const mobile = useAndroid();

  useEffect(() => {
    const change = () => { setPage(route()); };
    window.addEventListener('hashchange', change);
    return () => {
      window.removeEventListener('hashchange', change);
      watch.current?.abort(); historyWatch.current?.abort();
      if (currentImage.current) URL.revokeObjectURL(currentImage.current);
    };
  }, []);
  useEffect(() => {
    document.title = nav[page].label + ' · ClashCommand AI';
    window.scrollTo(0, 0);
    if (location.hash) focus.current?.focus({ preventScroll: true });
  }, [page]);

  const navigate = (destination: Page) => { location.hash = '/' + destination; };
  const refresh = useCallback(async () => {
    const [config, runs, homeVillage] = await Promise.allSettled([
      api<{ gemini_configured: boolean }>('/config'), api<Run[]>('/runs'), api<Village>('/villages/village-01'),
    ]);
    setOnline(config.status === 'fulfilled');
    setProvider(config.status === 'fulfilled' ? config.value.gemini_configured : null);
    if (runs.status === 'fulfilled') setRecent(runs.value);
    if (homeVillage.status === 'fulfilled') setFixture(homeVillage.value);
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  async function track(id: string, kind: RunKind, signal: AbortSignal) {
    setRetryRun(undefined);
    const publish = kind === 'battle' ? setBattle : setVillage;
    try {
      await followRun(id, publish, signal);
    } catch (error) {
      if (!signal.aborted) setRetryRun({ id, kind });
      throw error;
    }
  }

  async function execute(kind: RunKind, submit: (signal: AbortSignal) => Promise<{run_id: string}>, retry?: string) {
    if (lock.current) return;
    lock.current = true; setBusyKind(kind); setWatchError(undefined); setRetryRun(undefined);
    const controller = new AbortController();
    watch.current = controller;
    try {
      const id = retry || (await submit(controller.signal)).run_id;
      await track(id, kind, controller.signal);
    } catch (error) { if (!controller.signal.aborted) setWatchError({ kind, message: getError(error) }); }
    finally {
      lock.current = false; setBusyKind(undefined); watch.current = undefined;
      void refresh();
    }
  }

  function showImage(file: Blob, label: string, type: ScoutSource['type']) {
    if (currentImage.current) URL.revokeObjectURL(currentImage.current);
    const url = URL.createObjectURL(file);
    currentImage.current = url;
    setSource({ url, file, label, type });
    setScoutImageError('');
    setBattle(undefined);
    setWatchError(undefined);
    setRetryRun(undefined);
  }

  const showAutomaticScout = useEffectEvent((file: Blob, requestImage: string | undefined) => {
    if (currentImage.current === requestImage && !lock.current) {
      showImage(file, new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }), 'automatic');
    }
  });
  const scoutSession = mobile.session?.id;
  const scoutFrame = mobile.session?.auto && mobile.session.phase !== 'DISCONNECTED' ? mobile.session.auto_snapshot : null;
  useEffect(() => {
    if (!scoutSession || !scoutFrame || busyKind) return;
    const key = scoutSession + '/' + scoutFrame;
    if (key === lastAutoImage.current) return;
    const controller = new AbortController();
    const requestImage = currentImage.current;
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(8_000)]);
    void loadScoutImage(scoutSession, scoutFrame, signal).then((file) => {
      if (controller.signal.aborted) return;
      lastAutoImage.current = key;
      showAutomaticScout(file, requestImage);
    }).catch(() => {
      if (!controller.signal.aborted) setScoutImageError('The automatic screenshot could not be loaded. Capture the live preview to try again.');
    });
    return () => controller.abort();
  }, [scoutSession, scoutFrame, busyKind]);

  function analyze(file: Blob, inventory: Inventory) {
    setBattle(undefined);
    return execute('battle', async (signal) => {
      const form = new FormData();
      form.set('request', JSON.stringify({
        kind: 'battle', mode: 'gemini', strategy: 'advisory', inventory,
        profile: { id: 'profile-01', version: 1 },
      }));
      form.set('image', file, file.type === 'image/png' ? 'base.png' : 'base.jpg');
      return api<{run_id: string}>('/runs', 'POST', form, signal);
    });
  }

  async function captured(file: Blob, runId?: string) {
    showImage(file, new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }), 'android');
    if (runId) await execute('battle', async () => ({ run_id: runId }));
  }

  function submitVillage(input?: Village) {
    if (lock.current) return Promise.resolve();
    setVillage(undefined);
    return execute('village', async (signal) => {
      const snapshot = input ?? fixture ?? await api<Village>('/villages/village-01', 'GET', undefined, signal);
      setPlannedVillage(snapshot);
      return api<{run_id: string}>('/runs', 'POST', { kind: 'village', mode: 'fixture', village: reference(snapshot) }, signal);
    });
  }

  function planHomeVillage(input: VillagePlanningInput) {
    if (lock.current) return Promise.resolve();
    setVillage(undefined);
    return execute('village', async (signal) => {
      const result = await api<{ village: Village; run_id: string }>('/villages/plans', 'POST', input, signal);
      setPlannedVillage(result.village);
      return result;
    });
  }

  function reloadProgress() {
    if (retryRun) return execute(retryRun.kind, () => Promise.reject(new Error('No prior run')), retryRun.id);
  }

  function inspect(run: Run) {
    navigate('activity'); setHistoryTarget(run); setFilter('all'); setHistory(undefined); setHistoryError(''); setHistoryBusy(true);
    historyWatch.current?.abort();
    const controller = new AbortController();
    historyWatch.current = controller;
    void followRun(run.run_id, setHistory, controller.signal).catch((error) => {
      if (!controller.signal.aborted) setHistoryError(getError(error));
    }).finally(() => { if (!controller.signal.aborted) setHistoryBusy(false); });
  }

  const runSnapshots = [battle, village].flatMap((value) => value ? [value] : []);
  const activeHistory = history ?? (!historyTarget ? runSnapshots.find((run) => terminal(run.run.status)) : undefined);
  const current = nav[page];
  const retries = retryRun?.kind;

  return <div className="app-shell">
    <a className="skip-link" href="#workspace" onClick={(event) => { event.preventDefault(); workspace.current?.focus(); }}>Skip to workspace</a>
    <header className="top-rail">
      <div className="top-rail-inner">
        <a href="#/attack" className="brand"><span className="brand-mark" aria-hidden="true"><Shield size={27}/><Crown size={19}/></span><span>ClashCommand <em>AI</em><small>Intelligent War Room for Clash of Clans</small></span></a>
        <nav aria-label="Workspace navigation">{(Object.entries(nav) as [Page, typeof current][]).map(([key, { label, icon: Icon }]) =>
          <a href={'#/' + key} key={key} aria-current={page === key ? 'page' : undefined}><Icon size={16}/><span>{label}</span></a>)}</nav>
        <div className="header-actions" role="status">
          <Badge tone={online ? 'success' : online === false ? 'danger' : 'neutral'}><i className="status-dot"/> {online ? 'API connected' : online === false ? 'API unavailable' : 'Connecting'}</Badge>
          {online === false && <button className="text-action" onClick={() => void refresh()}>Retry</button>}
        </div>
      </div>
    </header>
    <nav className="side-rail" aria-label="Quick navigation">
      <a href="#/attack" aria-label="Open home" title="Home"><House size={26}/></a>
      {(Object.entries(nav) as [Page, typeof current][]).map(([key, { label, icon: Icon }]) =>
        <a href={'#/' + key} key={key} aria-label={'Open ' + label} title={label} aria-current={page === key ? 'page' : undefined}><Icon size={27}/></a>)}
    </nav>
    <div className="masthead">
      <div className="page-header">
        {page === 'attack' && <span className="hero-crest" aria-hidden="true"><Shield size={86}/><Swords size={68}/></span>}
        <div><h1 tabIndex={-1} ref={focus}>{current.label}</h1><p>{current.description}</p></div>
      </div>
    </div>
    <main id="workspace" ref={workspace} tabIndex={-1} className="grid gap-4">
      {watchError && page === (watchError.kind === 'battle' ? 'attack' : 'village') && <ErrorNote message={watchError.message}/>}
      {page === 'attack' && <WarRoom source={source} snapshot={battle} mobile={mobile} configured={provider} busy={Boolean(busyKind)}
        onImage={showImage} onAnalyze={analyze} onCaptured={captured} scoutImageError={scoutImageError}
        retry={retries === 'battle' ? () => void reloadProgress() : undefined}
        openLog={() => { if (battle) inspect(battle.run); else navigate('activity'); }}/>}
      {page === 'village' && <VillagePlanner fixture={fixture} plannedVillage={plannedVillage} snapshot={village}
        busy={Boolean(busyKind)} retry={retries === 'village' ? reloadProgress : undefined} run={submitVillage} planHome={planHomeVillage}/>}
      {page === 'monitor' && <BattleMonitor profile={battle?.run.input.id ?? 'profile-01'}
        runId={battle?.run.status === 'approved' ? battle.run.run_id : undefined}/>}
      {page === 'simulation' && <SimulationLab session={simulator}
        policyRunId={battle?.run.result?.kind === 'battle' && battle.run.result.contingency ? battle.run.run_id : undefined}/>}
      {page === 'memory' && <BattleMemory key={battle?.run.input.id ?? 'profile-01'} profile={battle?.run.input.id ?? 'profile-01'}/>}
      {page === 'activity' && <>
        <Panel title="Agent workflow" icon={<Shield/>}>
          <AgentFlow/>
          <AgentRoster snapshots={activeHistory ? [activeHistory] : runSnapshots}/>
        </Panel>
        <div className="two-col">
          <Panel title="Event timeline" icon={<Activity/>} actions={activeHistory && <label className="inline-label">Agent<select aria-label="Agent" value={filter} onChange={(event) => setFilter(event.target.value)}>
            <option value="all">All agents</option>{Array.from(new Set(activeHistory.events.map(({ stage }) => stage))).map((stage) =>
              <option key={stage} value={stage}>{stage}</option>)}
          </select></label>}>
            {historyBusy && <p className="progress-line" role="status">Loading run events…</p>}
            {historyError && <><ErrorNote message={historyError}/>{historyTarget && <button className="button" onClick={() => inspect(historyTarget)}>Reload timeline</button>}</>}
            {activeHistory?.run.error && <ErrorNote message={activeHistory.run.error.message}/>}
            <Timeline events={activeHistory?.events.filter(({ stage }) => filter === 'all' || stage === filter) ?? []}/>
          </Panel>
          <div className="stack">
            <Panel title="Recent runs" icon={<LayoutDashboard/>}><RunList runs={recent} onSelect={inspect}/></Panel>
            <Panel title="Simulation activity" icon={<FlaskConical/>}>{simulator.events.length ? <ul className="readout">
              {simulator.events.slice(0,8).map((event) => <li key={event.id} className={event.tone}>{event.text}</li>)}</ul> :
              <Empty>Start a training session to inspect local decisions.</Empty>}</Panel>
          </div>
        </div>
      </>}
    </main>
    <footer className="site-foot"><Crosshair size={15}/> ClashCommand <span aria-hidden="true">/</span> Independent strategy companion</footer>
  </div>;
}

createRoot(document.getElementById('root')!).render(<App/>);
