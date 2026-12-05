import { useEffect, useState, type FormEvent } from 'react';
import { History, ShieldCheck } from 'lucide-react';
import { api, getError, title, type Plan } from './api';
import { Badge, Empty, ErrorNote, Panel } from './ui';

type Checkpoint = {
  id: string; phase: string; expected: string; completion: string; failure: string;
  units: string[]; contingency: string | null; status: 'pending' | 'completed' | 'failed' | 'uncertain'; observed: string | null;
};
type RecoveryEntry = {
  checkpoint: string; kind: string; evidence_id: string; observed: string;
  at: string; state_version: number; recommendation: string | null; validation: string; revision: number | null;
};
export type RecoveryView = {
  original: Plan | null; active_plan: Plan | null; checkpoints: Checkpoint[]; timeline: RecoveryEntry[]; revisions: number;
};
type Source = 'live' | 'replay' | 'simulation';
type Experience = {
  id: string; source: Source; observation_source: string; started_at: string; updated_at: string; synthetic: boolean;
  outcome: string | null; feedback: string | null; latency_ms: number | null; recovery: RecoveryView;
  usage: Record<string, { actual: { total?: number }; estimated: number }>;
};
type MemoryPage = {
  battles: Experience[]; patterns: Record<Source, { kind: string; battles: number; recommendation: string }[]>;
};

function loadout(plan: Plan) {
  return [...Object.entries(plan.army), ...Object.entries(plan.spells)].map(([unit, amount]) => title(unit) + ' ? ' + amount)
    .concat(plan.hero_ids.map(title)).join(' ? ') || 'Conditional loadout';
}

export function RecoveryMonitor({ recovery, synthetic = false }: { recovery?: RecoveryView; synthetic?: boolean }) {
  const active = recovery?.checkpoints.find((item) => item.status === 'pending');
  return <Panel title="Strategy Recovery Monitor" icon={<ShieldCheck size={19}/>} className="recovery-monitor"
    actions={synthetic && <Badge tone="purple">Synthetic simulation</Badge>}>
    {!recovery ? <Empty>Start a battle or simulation to track checkpoints.</Empty> : <>
      {recovery.original && <p className="small"><b>Original plan</b> ? {loadout(recovery.original)} ? entry{' '}
        {Math.round(recovery.original.entry.x * 100)}%, {Math.round(recovery.original.entry.y * 100)}%</p>}
      {recovery.active_plan && recovery.revisions > 0 && <p className="small"><b>Active revision {recovery.revisions}</b> ? {loadout(recovery.active_plan)}</p>}
      {active && <p className="small"><b>Active checkpoint</b> ? {active.expected}</p>}
      <ol className="review-list">{recovery.checkpoints.map((item) => <li key={item.id}>
        <b>{item.phase} ? {title(item.status)}</b>
        <p>Expected {item.expected}. Observed {item.observed ?? 'unknown'}.</p>
        {item.units.length > 0 && <small>{item.units.map(title).join(', ')}</small>}
      </li>)}</ol>
      <h3>Recovery timeline</h3>
      {recovery.timeline.length ? <ol className="review-list" aria-live="polite">{recovery.timeline.map((item) =>
        <li key={item.evidence_id}><b>{title(item.kind)}{item.revision && ' ? Revision ' + item.revision}</b>
          <p>{item.observed} {item.recommendation}</p>
          <small>{item.validation} ? observation {item.state_version}</small>
        </li>)}</ol> : <p className="small muted">No supported deviations recorded.</p>}
    </>}
  </Panel>;
}

function Feedback({ battle, profile, onSave }: { battle: Experience; profile: string; onSave: (battle: Experience) => void }) {
  const [note, setNote] = useState(battle.feedback ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  async function submit(event: FormEvent) {
    event.preventDefault();
    setSaving(true); setError('');
    try {
      onSave(await api<Experience>('/battle-memory/' + encodeURIComponent(profile) + '/' + encodeURIComponent(battle.id) + '/feedback',
        'PUT', { note: note.trim() }));
    } catch (error) { setError(getError(error)); }
    finally { setSaving(false); }
  }
  return <form className="stack" onSubmit={(event) => void submit(event)}>
    <label>Player feedback<textarea value={note} maxLength={500} onChange={(event) => setNote(event.target.value)}/></label>
    <button className="button" disabled={saving || !note.trim() || note.trim() === battle.feedback}>Save feedback</button>
    {error && <ErrorNote message={error}/>}
  </form>;
}

export function BattleMemory({ profile }: { profile: string }) {
  const [memory, setMemory] = useState<MemoryPage>();
  const [error, setError] = useState('');
  useEffect(() => {
    const request = new AbortController();
    void api<MemoryPage>('/battle-memory/' + encodeURIComponent(profile), 'GET', undefined, request.signal)
      .then(setMemory).catch((error) => { if (!request.signal.aborted) setError(getError(error)); });
    return () => request.abort();
  }, [profile]);
  return <div className="two-col">
    <Panel title="Battle history" icon={<History/>}>
      {error && <ErrorNote message={error}/>}
      {!memory ? !error && <p role="status">Loading battles…</p> : !memory.battles.length && <Empty>
        No battles recorded for this profile. Start a <a href="#/simulation">Simulation</a>, save a review in <a href="#/monitor">Replay</a>,
        or start live coaching and let it detect an active battle. Screenshot analysis creates an attack plan in the Operations Log.
      </Empty>}
      {memory?.battles.map((battle) => <details className="review-details" key={battle.id}>
        <summary>{battle.synthetic ? 'Synthetic ' + battle.source : title(battle.source)} ? {new Date(battle.started_at).toLocaleString()}</summary>
        <p>{battle.outcome ?? 'Outcome unknown'} ? {battle.observation_source}</p>
        {battle.latency_ms != null && <p className="small">Latest recorded latency {battle.latency_ms.toFixed(1)} ms</p>}
        {Object.keys(battle.usage).length > 0 && <ul className="readout">{Object.entries(battle.usage).map(([id, usage], index) =>
          <li key={id}>Coaching session {index + 1} ? {usage.actual.total ?? 'Unknown'} reported ? {usage.estimated} estimated tokens</li>)}</ul>}
        {battle.recovery.timeline.map((item) => <p key={item.evidence_id}>{item.observed} {item.recommendation} ? {item.validation}</p>)}
        <Feedback battle={battle} profile={profile} onSave={(saved) => setMemory((previous) => previous && ({
          ...previous, battles: previous.battles.map((row) => row.id === saved.id ? saved : row),
        }))}/>
      </details>)}
    </Panel>
    <Panel title="Recurring observations" icon={<ShieldCheck/>}>
      {!memory || Object.values(memory.patterns).every((patterns) => !patterns.length) ?
        <Empty>Patterns appear once supported by two battles of the same type.</Empty> :
        Object.entries(memory.patterns).flatMap(([kind, patterns]) => patterns.map((item) =>
          <p key={kind + item.kind}><b>{kind === 'simulation' ? 'Synthetic training' : title(kind)} ? {title(item.kind)}</b>
            {' ? '}{item.battles} battles<br/>{item.recommendation}</p>))}
    </Panel>
  </div>;
}
