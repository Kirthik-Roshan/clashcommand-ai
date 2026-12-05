import { useEffect, useState, type FormEvent } from 'react';
import { CalendarClock, Coins, Hammer, ShieldCheck } from 'lucide-react';
import { type Schedule, type Snapshot, type Village, type VillagePlanningInput, api, getError, title } from './api';
import { Badge, Empty, ErrorNote, Panel, ReviewList, RunBadge } from './ui';
import { HomeVillage } from './HomeVillage';

const date = (value: string) => new Date(value).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZoneName: 'short' });
const fieldDate = (value: string) => value.slice(0,16);
const elapsed = (start: string, end: string) => (Date.parse(end) - Date.parse(start)) / 3600000;

export function VillagePlanner({ fixture, plannedVillage, snapshot, busy, retry, run, planHome }: {
  fixture?: Village; plannedVillage?: Village; snapshot?: Snapshot; busy: boolean; retry?: () => void;
  run: (village?: Village) => Promise<void>;
  planHome: (input: VillagePlanningInput) => Promise<void>;
}) {
  const [editable, setEditable] = useState(false);
  const [gold, setGold] = useState(0);
  const [elixir, setElixir] = useState(0);
  const [builders, setBuilders] = useState(0);
  const [lab, setLab] = useState(true);
  const [war, setWar] = useState<Village['war_status']>('scheduled');
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [candidates, setCandidates] = useState<string[]>([]);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!fixture) return;
    setGold(fixture.balances.gold ?? 0); setElixir(fixture.balances.elixir ?? 0);
    setBuilders(fixture.slots.filter((slot) => slot.kind === 'builder').length);
    setLab(fixture.slots.some((slot) => slot.kind === 'lab')); setWar(fixture.war_status);
    setCandidates(fixture.candidate_ids);
    if (fixture.war_window) { setStart(fieldDate(fixture.war_window.start)); setEnd(fieldDate(fixture.war_window.end)); }
  }, [fixture]);

  const submit = async (event: FormEvent) => {
    event.preventDefault(); setError(''); setSaving(true);
    try {
      const village = editable ? await api<Village>('/demo/villages', 'POST', {
        gold, elixir, builder_count: builders, lab_ready: lab, candidate_ids: candidates, war_status: war,
        war_window: war === 'scheduled' ? { start: start + ':00Z', end: end + ':00Z' } : null,
      }) : undefined;
      await run(village);
    } catch (failure) { setError(getError(failure)); }
    finally { setSaving(false); }
  };

  const plan = snapshot?.run.result?.kind === 'village' ? snapshot.run.result.plan : undefined;
  const currentVillage = plannedVillage;
  return <div className="two-col">
    <HomeVillage busy={busy || saving} plan={planHome}/>
    <Panel title="Upgrade timeline" caption="A deterministic schedule based on the run’s pinned village snapshot." icon={<CalendarClock/>} actions={<RunBadge run={snapshot?.run}/>}>
      {plan ? <ScheduleChart plan={plan} village={currentVillage}/> : <Empty>Plan upgrades to see the builder and laboratory timeline.</Empty>}
      {snapshot?.run.error && <ErrorNote message={snapshot.run.error.message}/>}
      {busy && <div role="status" className="progress-line">Tracking the schedule…</div>}
      {retry && <button className="button" onClick={retry}>Reload schedule progress</button>}
    </Panel>
    <Panel title="Training village" caption="Practice with synthetic upgrade data" icon={<Hammer/>}>
      <details className="village-training"><summary>Open training setup</summary>
      <form className="stack" onSubmit={submit}>
        <fieldset disabled={busy || saving || !fixture}><legend>Planning snapshot</legend>
          <label className="check"><input type="checkbox" checked={editable} onChange={(event) => setEditable(event.target.checked)}/> Edit training inputs</label>
          {editable ? <>
            <div className="form-grid">
              <label>Gold<input type="number" min="0" required value={gold} onChange={(event) => setGold(event.target.valueAsNumber || 0)}/></label>
              <label>Elixir<input type="number" min="0" required value={elixir} onChange={(event) => setElixir(event.target.valueAsNumber || 0)}/></label>
              <label>Available builders<input type="number" min="0" max="6" required value={builders} onChange={(event) => setBuilders(event.target.valueAsNumber || 0)}/></label>
              <label>War status<select value={war} onChange={(event) => setWar(event.target.value as Village['war_status'])}>
                <option value="scheduled">Scheduled</option><option value="none">No war</option><option value="unknown">Unknown</option></select></label>
              {war === 'scheduled' && <>
                <label>War start (UTC)<input type="datetime-local" required value={start} onChange={(event) => setStart(event.target.value)}/></label>
                <label>War end (UTC)<input type="datetime-local" required value={end} onChange={(event) => setEnd(event.target.value)}/></label>
              </>}
              <label className="check"><input type="checkbox" checked={lab} onChange={(event) => setLab(event.target.checked)}/> Laboratory available</label>
            </div>
            <div className="options"><b>Upgrade candidates</b>{fixture?.candidate_ids.map((id) => <label className="check" key={id}>
              <input type="checkbox" checked={candidates.includes(id)} onChange={(event) => setCandidates(fixture.candidate_ids.filter(
                (candidate) => candidate === id ? event.target.checked : candidates.includes(candidate)))}/>{title(id)}
            </label>)}</div>
          </> : fixture && <dl className="stats two"><div><dt>Gold</dt><dd>{fixture.balances.gold}</dd></div><div><dt>Elixir</dt><dd>{fixture.balances.elixir}</dd></div>
            <div><dt>Builder slots</dt><dd>{fixture.slots.filter(({kind}) => kind === 'builder').length}</dd></div>
            <div><dt>Lab slots</dt><dd>{fixture.slots.filter(({kind}) => kind === 'lab').length}</dd></div></dl>}
        </fieldset>
        {error && <ErrorNote message={error}/>}
        <button className="button primary" disabled={busy || saving || !fixture}><CalendarClock size={17}/>{busy || saving ? 'Planning…' : 'Plan upgrades'}</button>
      </form>
      </details>
    </Panel>
    <Panel title="Resources & availability" icon={<Coins/>}>
      {currentVillage ? <>
        <ul className="readout">{currentVillage.slots.map((slot) => <li key={slot.id}><b>{title(slot.id)}</b><span>{date(slot.available_at)}</span></li>)}</ul>
        {currentVillage.war_window && <p className="muted">War window · {date(currentVillage.war_window.start)} – {date(currentVillage.war_window.end)}</p>}
        {currentVillage.required_hero_ids.length > 0 && <p className="muted">Reserved heroes · {currentVillage.required_hero_ids.map(title).join(', ')}</p>}
        {currentVillage.cwl_windows?.map((window) => <p className="muted" key={window.start}>
          Estimated CWL · {date(window.start)} – {date(window.end)}</p>)}
        <ul className="readout">{Object.entries(currentVillage.balances).map(([resource, total]) => {
          const spent = plan?.scheduled.reduce((sum, item) => sum + (item.cost[resource] ?? 0), 0) ?? 0;
          return <li key={resource}><b>{title(resource)}</b><span>{spent.toLocaleString()} allocated / {total.toLocaleString()} available</span></li>;
        })}</ul>
      </> : <Empty>Run the planner to see resource allocations and slot availability.</Empty>}
    </Panel>
    <Panel title="Schedule review" icon={<ShieldCheck/>}><ReviewList snapshot={snapshot}/></Panel>
  </div>;
}

function ScheduleChart({ plan, village }: { plan: Schedule; village?: Village }) {
  const start = village?.as_of || plan.scheduled[0]?.start;
  const windows = village?.war_window ? [village.war_window] : village?.cwl_windows ?? [];
  const upgradeName = (id: string) => village?.upgrade_names?.[id] ?? title(id);
  const span = start ? Math.max(1, ...plan.scheduled.map((item) => elapsed(start, item.end)),
    ...windows.map((window) => elapsed(start, window.end))) : 1;
  const fraction = (point: string) => start ? Math.max(0, elapsed(start, point) / span * 100) : 0;
  return <>
    {plan.scheduled.length ? <ul className="schedule">{plan.scheduled.map((item) => <li key={item.upgrade_id}>
      <div><strong>{upgradeName(item.upgrade_id)}</strong><small>{title(item.slot_id)} · {Number(elapsed(item.start,item.end).toFixed(2))}h</small></div>
      <div className="bar" aria-label={`${date(item.start)} to ${date(item.end)}`}>
        {windows.map((window) => <span key={window.start} className="war-window"
          style={{ left: fraction(window.start) + '%', width: (fraction(window.end) - fraction(window.start)) + '%' }}/>)}
        <span className={item.slot_id.startsWith('lab') ? 'lab' : ''} style={{ left: fraction(item.start) + '%', width: (fraction(item.end) - fraction(item.start)) + '%' }}/>
      </div>
      <small>{date(item.start)} – {date(item.end)} · {Object.entries(item.cost).map(([name, amount]) => `${amount.toLocaleString()} ${title(name)}`).join(', ')}</small>
    </li>)}</ul> : <Empty>No upgrades could be scheduled with these inputs.</Empty>}
    {windows.length > 0 && <p className="small muted">{village?.war_window ? 'Amber marks the war window.' : 'Amber marks estimated CWL protection.'}</p>}
    {plan.deferred.map((item) => <p className="note warning" key={item.upgrade_id}><Badge tone="warning">Deferred</Badge>
      {upgradeName(item.upgrade_id)} · {item.reason_code === 'WAR_HERO_UNAVAILABLE' ? 'Hero needed during war' :
        item.reason_code === 'CWL_HERO_UNAVAILABLE' ? 'No room outside CWL in the 30-day plan' : title(item.reason_code)}</p>)}
  </>;
}
