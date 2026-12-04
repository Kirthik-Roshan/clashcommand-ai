import { useEffect, useRef, useState } from 'react';
import { CirclePlay, Crosshair, FlaskConical, Pause, RotateCcw, Zap } from 'lucide-react';
import { type Simulation, ApiError, api, clock, getError, ms, title } from './api';
import { RecoveryMonitor } from './BattleMemory';
import { Badge, Empty, ErrorNote, Panel } from './ui';

export type TacticalEvent = { id: string; at: string; text: string; tone?: string };
export type SimulationSession = ReturnType<typeof useSimulation>;

export function useSimulation() {
  const [state, setState] = useState<Simulation>();
  const [events, setEvents] = useState<TacticalEvent[]>([]);
  const [decision, setDecision] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const locked = useRef(false);
  const session = useRef<Simulation | undefined>(undefined);

  async function transact(task: () => Promise<void>) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError('');
    try { await task(); }
    catch (error) { setError(getError(error)); }
    finally { locked.current = false; setBusy(false); }
  }

  async function start(scenario = 'low-hero-health', policyRunId?: string) {
    await transact(async () => {
      const params = new URLSearchParams({ scenario });
      if (policyRunId) params.set('policy_run_id', policyRunId);
      const fresh = await api<Simulation>('/simulations?' + params, 'POST');
      const previous = session.current;
      session.current = fresh; setState(fresh); setDecision(undefined); setEvents([]);
      if (previous) await api('/simulations/' + previous.state.id, 'DELETE').catch(() => undefined);
    });
  }

  async function advance(autoDecide = true, inject = false, cast = false) {
    const previous = session.current;
    if (!previous || previous.finished) return;
    await transact(async () => {
      const path = '/simulations/' + previous.state.id;
      let next: Simulation;
      try {
        next = await api<Simulation>(path + '/step', 'POST', { expected_version: previous.state.version, auto_decide: autoDecide, inject_damage: inject, cast_spell: cast });
      } catch (failure) {
        if (!(failure instanceof ApiError) || failure.code !== 'STALE_SIMULATION') throw failure;
        next = await api<Simulation>(path);
      }
      session.current = next; setState(next);
      if (next.decision_ms !== null) setDecision(next.decision_ms);
      const alerts: TacticalEvent[] = next.events.map((event) => ({
        id: event.id, at: event.at, tone: event.kind === 'hero_hp_low' ? 'warning' : undefined,
        text: ({
          hero_hp_low: `Low hero health observed at ${event.value}%.`,
          timer_changed: `${event.value}s remaining`,
          trap_triggered: `Injected trap dealt ${event.value} damage.`,
          spell_cast: `Demo spell dealt ${event.value} defense damage.`,
        })[event.kind],
      }));
      next.actions.forEach((action) => alerts.push({
        id: action.trigger_event_id + ':action', at: next.events.at(-1)?.at ?? new Date().toISOString(),
        text: `Hero ability activated. Recovered to ${next.state.actors[action.actor_id].hp}% HP.`, tone: 'success',
      }));
      if (next.decision && next.decision.outcome !== 'applied') alerts.push({
        id: next.decision.trigger_event_id + ':decision', at: next.events.at(-1)?.at ?? new Date().toISOString(),
        text: `Ability declined · ${title(next.decision.outcome)}`, tone: 'warning',
      });
      setEvents((prev) => [...alerts.filter((item) => !prev.some(({ id }) => id === item.id)).reverse(), ...prev].slice(0, 60));
    });
  }
  return { state, events, decision, busy, error, start, advance };
}

export function SimulationLab({ session, policyRunId }: { session: SimulationSession; policyRunId?: string }) {
  const { state, events, decision, busy, error, start, advance } = session;
  const [scenario, setScenario] = useState(state?.scenario_id ?? 'low-hero-health');
  const [playing, setPlaying] = useState(false);
  const [autoDecide, setAutoDecide] = useState(true);
  const [speed, setSpeed] = useState(1);
  const [useApproved, setUseApproved] = useState(false);
  const callback = useRef(advance);
  useEffect(() => { callback.current = advance; }, [advance]);
  useEffect(() => {
    if (!playing || busy || !state || state.finished || error) return;
    const id = window.setTimeout(() => void callback.current(autoDecide), 1000 / speed);
    return () => window.clearTimeout(id);
  }, [playing, busy, state, autoDecide, speed, error]);
  useEffect(() => { if (state?.finished || error) setPlaying(false); }, [state?.finished, error]);

  const hero = state?.state.actors['demo-hero'];
  const units = state?.field ?? [];
  const spell = state?.state.inventory['demo-spell'] ?? 0;
  const enabled = Boolean(state && !state.finished);
  return <div className="two-col">
    <Panel title="Training battlefield" icon={<Crosshair/>} actions={<Badge tone="purple">Synthetic simulation</Badge>}>
      <div className="sim-grid" aria-label="Training field">
        <span className="map-label">{state ? title(state.scenario_id) : 'Select a scenario'}</span>
        <div className="sim-clock"><small>TIME LEFT</small><strong>{state ? clock(state.state.remaining_seconds) : '—'}</strong></div>
        {units.map((unit) => <span className={`sim-unit ${unit.role} ${unit.hp === 0 ? 'defeated' : ''}`} key={unit.id}
          style={{ left: unit.position.x * 100 + '%', top: unit.position.y * 100 + '%' }} title={`${title(unit.id)} · ${unit.hp} HP`}>
          <span>{unit.role === 'hero' ? '★' : unit.role === 'defense' ? '▣' : '▲'}</span><b>{unit.hp}</b>
        </span>)}
      </div>
      <dl className="stats three"><div><dt>Hero health</dt><dd>{hero ? hero.hp + '%' : '—'}</dd>{hero && <progress aria-label="Hero health" max="100" value={hero.hp}/>}</div>
        <div><dt>Ability</dt><dd>{hero ? hero.ability_available ? 'Ready' : 'Spent' : '—'}</dd></div>
        <div><dt>Local decision</dt><dd>{decision === undefined ? '—' : ms(decision)}</dd></div></dl>
    </Panel>
    <Panel title="Simulation controls" icon={<FlaskConical/>}>
      <div className="stack">
        <label>Scenario<select aria-label="Scenario" value={scenario} onChange={(event) => setScenario(event.target.value)} disabled={busy || playing}>
          <option value="low-hero-health">Low-health hero</option><option value="sustained-pressure">Sustained pressure</option>
        </select></label>
        <label>Playback speed<select value={speed} onChange={(event) => setSpeed(Number(event.target.value))}>
          <option value="0.5">½×</option><option value="1">1×</option><option value="2">2×</option>
        </select></label>
        <label className="check"><input type="checkbox" checked={autoDecide} onChange={(event) => setAutoDecide(event.target.checked)}/> Automatic ability decisions</label>
        {policyRunId && <label className="check"><input type="checkbox" checked={useApproved}
          onChange={(event) => setUseApproved(event.target.checked)}/> Use approved hero contingency</label>}
        <div className="toolbar">
          <button className="button primary" disabled={busy || playing} onClick={() => void start(scenario, useApproved ? policyRunId : undefined)}>
            <RotateCcw size={16}/>{state ? 'Reset scenario' : 'Start scenario'}</button>
          <button className="button" disabled={!enabled} onClick={() => setPlaying(!playing)}>{playing ? <Pause size={16}/> : <CirclePlay size={16}/>}
            {playing ? 'Pause' : 'Play'}</button>
          <button className="button" disabled={!enabled || busy || playing} onClick={() => void advance(autoDecide)}>Advance 5s</button>
          <button className="button" disabled={!enabled || busy || playing} onClick={() => void advance(true)}><Zap size={16}/> Run agent tick</button>
          <button className="button" disabled={!enabled || busy || playing} onClick={() => void advance(autoDecide, true)}>Inject trap damage</button>
          <button className="button" disabled={!enabled || busy || playing || !spell} onClick={() => void advance(autoDecide, false, true)}>Cast demo spell ({spell})</button>
        </div>
        {state?.finished && <p className="note success" role="status">Training session complete.</p>}
        {error && <ErrorNote message={error}/>}
      </div>
    </Panel>
    <Panel title="Tactical decision log" icon={<Zap/>}>
      {events.length ? <ol className="review-list" aria-live="polite">{events.map((event) => <li className={event.tone ?? ''} key={event.id}><b>{event.text}</b></li>)}</ol>
        : <Empty>Advance the simulation to inspect its timer, observations and validated decisions.</Empty>}
    </Panel>
    <RecoveryMonitor recovery={state?.recovery} synthetic/>
    <Panel title="State inspector" icon={<Crosshair/>}>
      {state ? <ul className="readout">{units.map((unit) => <li key={unit.id}><b>{title(unit.id)}</b><span>{unit.hp} HP</span></li>)}
        <li><b>Demo spell inventory</b><span>{spell}</span></li><li><b>State version</b><span>{state.state.version}</span></li>
        {state.policy && <li><b>Local policy threshold</b><span>{state.policy.hp_threshold}% hero HP</span></li>}</ul>
        : <Empty>Start a scenario to inspect actors and spell inventory.</Empty>}
    </Panel>
  </div>;
}
