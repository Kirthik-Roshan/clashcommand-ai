import { useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Activity, ArrowRight, ChevronRight, CircleDot, Crosshair, FlaskConical, Hammer, LayoutDashboard, Play, Radio, Shield, Swords } from 'lucide-react';
import '@fontsource-variable/inter';
import '@fontsource/barlow-condensed/latin-700.css';
import './styles.css';
import { api, followRun, getError, reference, terminal, type Profile, type Run, type RunKind, type Snapshot, type Village } from './api';
import { AgentRoster, Badge, Empty, ErrorNote, Panel, RunList, Timeline } from './ui';
import { WarRoom, type BattleInput } from './WarRoom';
import { VillagePlanner } from './Village';
import { SimulationLab, useSimulation } from './Simulation';
import { BattleMonitor } from './Monitor';

const nav = {
  overview: { label: 'Command Center', description: 'Plan a raid, review village readiness, and rehearse tactical decisions.', icon: LayoutDashboard },
  attack: { label: 'War Room', description: 'Scout an enemy base and inspect the Critic’s decision before acting.', icon: Crosshair },
  monitor: { label: 'Battle Monitor', description: 'Review recorded or mirrored gameplay with local frame observations.', icon: Radio },
  village: { label: 'Village Planner', description: 'Allocate resources and reserve your heroes for the next war.', icon: Hammer },
  simulation: { label: 'Simulation Lab', description: 'Rehearse local decisions in a synthetic battlefield.', icon: FlaskConical },
  activity: { label: 'Agent Command', description: 'Inspect measured events and the evidence behind each decision.', icon: Activity },
};
type Page = keyof typeof nav;
const stagePages = ['attack', 'simulation', 'village', 'activity'] as const;
const guides = [
  ['Scout and revise the attack', 'Read the Critic’s 11-slot rejection and the Chief Reviewer’s approval of the 10-slot revision.'],
  ['Observe a tactical reaction', 'Advance 5s to trigger the training hero’s ability.'],
  ['Plan around clan war', 'Review the lab and builder schedule and see why the hero upgrade was deferred.'],
  ['Inspect the decision trail', 'Select a recent run to see the measured timings, validation evidence, and revisions.'],
];
const isPage = (value: string): value is Page => Object.hasOwn(nav, value);
function route(): Page {
  const value = location.hash.replace(/^#\/?/, '');
  return isPage(value) ? value : 'overview';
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
  const [battleInput, setBattleInput] = useState<BattleInput>();
  const [battleImage, setBattleImage] = useState<string>();
  const [busyKind, setBusyKind] = useState<RunKind>();
  const [watchError, setWatchError] = useState<{ kind: RunKind; message: string }>();
  const [retryRun, setRetryRun] = useState<{id: string; kind: RunKind}>();
  const [history, setHistory] = useState<Snapshot>();
  const [historyBusy, setHistoryBusy] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [historyTarget, setHistoryTarget] = useState<Run>();
  const [filter, setFilter] = useState('all');
  const [guide, setGuide] = useState<number>();
  const [warKey, setWarKey] = useState(0);
  const lock = useRef(false);
  const watch = useRef<AbortController | undefined>(undefined);
  const focus = useRef<HTMLHeadingElement>(null);
  const historyWatch = useRef<AbortController | undefined>(undefined);
  const simulator = useSimulation();

  useEffect(() => {
    const change = () => { setPage(route()); };
    window.addEventListener('hashchange', change);
    return () => { window.removeEventListener('hashchange', change); watch.current?.abort(); historyWatch.current?.abort(); };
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

  useEffect(() => {
    if (!battleInput?.file) { setBattleImage(undefined); return; }
    const image = URL.createObjectURL(battleInput.file);
    setBattleImage(image);
    return () => URL.revokeObjectURL(image);
  }, [battleInput]);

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

  function submitBattle(input: BattleInput) {
    if (lock.current) return Promise.resolve();
    setBattle(undefined); setBattleInput(input);
    return execute('battle', async (signal) => {
      const profile = input.profile ?? await api<Profile>('/profiles/profile-01', 'GET', undefined, signal);
      const args = { kind: 'battle', mode: input.mode, profile: reference(profile) };
      if (input.mode === 'fixture') return api<{run_id: string}>('/runs', 'POST', { ...args, fixture_id: 'battle-01' }, signal);
      if (!input.file) throw new Error('Choose a PNG or JPEG screenshot.');
      const form = new FormData();
      form.set('request', JSON.stringify({ ...args, strategy: input.cloudStrategy ? 'gemini' : 'local' }));
      form.set('image', input.file);
      return api<{run_id: string}>('/runs', 'POST', form, signal);
    });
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

  async function startGuide() {
    setGuide(0); setWarKey((value) => value + 1); navigate('attack');
    await submitBattle({ mode: 'fixture' });
  }

  async function advanceGuide() {
    if (guide === undefined) return;
    if (page !== stagePages[guide]) { navigate(stagePages[guide]); return; }
    const step = guide + 1;
    if (step >= stagePages.length) { setGuide(undefined); navigate('overview'); return; }
    setGuide(step); navigate(stagePages[step]);
    if (step === 1) await simulator.start();
    if (step === 2) await submitVillage();
    if (step === 3 && village) inspect(village.run);
  }

  const runSnapshots = [battle, village].flatMap((value) => value ? [value] : []);
  const lastBattle = recent.find((run) => run.kind === 'battle');
  const lastVillage = recent.find((run) => run.kind === 'village');
  const activeHistory = history ?? (!historyTarget ? runSnapshots.find((run) => terminal(run.run.status)) : undefined);
  const current = nav[page];
  const retries = retryRun?.kind;

  return <>
    <a className="skip-link" href="#workspace" onClick={(event) => { event.preventDefault(); focus.current?.focus(); }}>Skip to workspace</a>
    <aside className="sidebar">
      <a href="#/overview" className="brand"><span className="brand-mark"><Shield size={20}/><Swords size={14}/></span><span>ClashCommand<small>AI WAR ROOM</small></span></a>
      <nav aria-label="Workspace navigation">{(Object.entries(nav) as [Page, typeof current][]).map(([key, { label, icon: Icon }]) =>
        <a href={'#/' + key} key={key} aria-current={page === key ? 'page' : undefined}>
          <Icon size={19}/><span>{label}</span>{page === key && <ChevronRight size={15} className="nav-arrow"/>}
        </a>)}</nav>
      <footer className="sidebar-footer"><CircleDot size={13}/> Advisory workspace</footer>
    </aside>
    <main id="workspace">
      <header className="page-header"><div><h1 tabIndex={-1} ref={focus}>{current.label}</h1><p>{current.description}</p></div>
        <div className="header-actions" role="status">
          <Badge tone={online ? 'success' : online === false ? 'danger' : 'neutral'}><i className="status-dot"/> {online ? 'API connected' : online === false ? 'API unavailable' : 'Connecting'}</Badge>
          {online === false && <button className="text-action" onClick={() => void refresh()}>Retry</button>}
        </div>
      </header>
      {watchError && page === (watchError.kind === 'battle' ? 'attack' : 'village') && <ErrorNote message={watchError.message}/> }
      {guide !== undefined && <section className="guide" aria-label="Guided demo">
        <div><small>GUIDED DEMO · {guide + 1} / {guides.length}</small><h2>{guides[guide][0]}</h2><p>{guides[guide][1]}</p></div>
        <div className="toolbar"><button className="button" onClick={() => setGuide(undefined)}>Exit guide</button>
          <button className="button primary" disabled={Boolean(busyKind) || simulator.busy} onClick={() => void advanceGuide()}>
            {page !== stagePages[guide] ? 'Return to step' : ['Open Simulation Lab', 'Open Village Planner', 'Open Agent Command', 'Finish demo'][guide]} <ArrowRight size={15}/>
          </button></div>
      </section>}

      {page === 'overview' && <>
        <section className="briefing" aria-labelledby="briefing-title"><div>
          <span className="eyebrow"><CircleDot size={15}/> SYNTHETIC TRAINING</span>
          <h2 id="briefing-title">Siege of Ember Pass</h2>
          <p>Scout a fortified village and watch the Critic turn a rejected army into an approved blueprint.</p>
          <button className="button primary" disabled={Boolean(busyKind)} onClick={() => void startGuide()}><Play size={17}/> Start guided demo <ArrowRight size={16}/></button>
        </div></section>
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-3">
          <Shortcut page="attack" headline="War Room" description={lastBattle ? `Latest attack · ${lastBattle.status.replaceAll('_',' ')}` : 'Scout a base and validate an attack.'} icon={Crosshair}/>
          <Shortcut page="village" headline="Village readiness" description={lastVillage ? `Latest schedule · ${lastVillage.status.replaceAll('_',' ')}` : 'Schedule upgrades and reserve heroes.'} icon={Hammer}/>
          <Shortcut page="simulation" headline="Simulation Lab" description={simulator.state ? `Training session · tick ${simulator.state.state.tick}` : 'Rehearse a local tactical reaction.'} icon={FlaskConical}/>
        </div>
        <div className="two-col">
          <Panel title="Recent activity" icon={<Activity/>} actions={<a className="text-action" href="#/activity">Agent Command <ArrowRight size={15}/></a>}>
            <RunList runs={recent.slice(0, 4)} onSelect={inspect}/>
          </Panel>
          <Panel title="Agent team" icon={<Shield/>}><AgentRoster snapshots={runSnapshots}/></Panel>
        </div>
      </>}
      {page === 'attack' && <WarRoom key={warKey} snapshot={battle} run={submitBattle} image={battleImage}
        busy={busyKind === 'battle'} locked={busyKind === 'village'} retry={retries === 'battle' ? reloadProgress : undefined}
        configured={provider} lastMode={battleInput?.mode} navigate={() => { if (battle) inspect(battle.run); else navigate('activity'); }}/>}
      {page === 'village' && <VillagePlanner fixture={fixture} plannedVillage={plannedVillage} snapshot={village}
        busy={Boolean(busyKind)} retry={retries === 'village' ? reloadProgress : undefined} run={submitVillage}/>}
      {page === 'monitor' && <BattleMonitor/>}
      {page === 'simulation' && <SimulationLab session={simulator}
        policyRunId={battle?.run.result?.kind === 'battle' && battle.run.result.contingency ? battle.run.run_id : undefined}/>}
      {page === 'activity' && <>
        <Panel title="Agent workflow" caption="Critic can return the battle proposal for revision. Village proposals go from Economy to Chief Reviewer." icon={<Shield/>}>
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
  </>;
}

function Shortcut({ page, headline, description, icon: Icon }: {
  page: Page; headline: string; description: string; icon: typeof Crosshair;
}) {
  return <a className="shortcut" href={'#/' + page}><span className="tile-icon gold"><Icon size={21}/></span>
    <span><b>{headline}</b><small>{description}</small></span><ArrowRight size={17}/></a>;
}

createRoot(document.getElementById('root')!).render(<App/>);
