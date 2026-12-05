import { useId, type ReactNode } from 'react';
import { Activity, ArrowRight, CircleAlert, Clock, Database, RotateCcw, ScanLine, ShieldCheck, Swords } from 'lucide-react';
import { type Event, type Run, type Snapshot, ms, time, title } from './api';

export function Badge({ children, tone = 'neutral' }: { children: ReactNode; tone?: string }) {
  return <span className={`badge ${tone}`}>{children}</span>;
}

export function Panel({ title, caption, actions, icon, children, className = '' }: {
  title: string; caption?: string; actions?: ReactNode; icon?: ReactNode; children: ReactNode; className?: string;
}) {
  const heading = useId();
  return <section className={`panel ${className}`} aria-labelledby={heading}>
    <header className="panel-header"><div><h2 id={heading}>{icon}{title}</h2>{caption && <p>{caption}</p>}</div>{actions}</header>
    {children}
  </section>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>;
}

export function ErrorNote({ message }: { message: string }) {
  return <div className="note danger" role="alert"><CircleAlert size={17}/><span>{message}</span></div>;
}

export function RunBadge({ run }: {run?: Run}) {
  const tone = run?.status === 'approved' ? 'success' : run?.status === 'failed' || run?.status === 'rejected' ? 'danger' : 'neutral';
  return <Badge tone={tone}>{run ? title(run.status) : 'Ready'}</Badge>;
}

export const roster = [
  { id: 'scout', name: 'Scout', detail: 'Interprets visible structures', icon: ScanLine, tone: 'blue' },
  { id: 'tactician', name: 'Battle Tactician', detail: 'Builds and revises the proposal', icon: Swords, tone: 'purple' },
  { id: 'critic', name: 'Critic', detail: 'Checks capabilities and evidence', icon: ShieldCheck, tone: 'gold' },
  { id: 'economy', name: 'Economy Agent', detail: 'Schedules builder and lab work', icon: Database, tone: 'gold' },
  { id: 'reviewer', name: 'Chief Reviewer', detail: 'Publishes the validated result', icon: Activity, tone: 'success' },
];

export function eventSummary(event: Event) {
  const { kind, data } = event;
  if (kind === 'validation_completed') return data.passed ? 'Deterministic checks passed'
    : data.issues?.map(({ message, code }) => `${code} · ${message}`).join(' / ') || 'Validation failed';
  if (kind === 'tool_completed') return data.tool ? title(data.tool) : 'Tool completed';
  if (kind === 'revision_requested') return data.issue_codes?.join(' · ') || 'Revision requested';
  if (kind === 'run_finished') return [data.status && title(data.status), data.code].filter(Boolean).join(' · ');
  if (kind === 'observations_recorded') return `${data.observations?.length ?? 0} candidates · ${title(data.source || 'unknown')}`;
  if (kind === 'proposal_created') return `Proposal ${event.attempt ?? '—'} · ${title(data.source || 'unknown')}`;
  return title(kind);
}

export function AgentFlow() {
  const pathways = [
    { name: 'Battle', stages: ['scout', 'tactician', 'critic', 'reviewer'], revision: 'Critic returns failed checks to Battle Tactician' },
    { name: 'Village', stages: ['economy', 'reviewer'], revision: 'Chief Reviewer returns scheduling conflicts to Economy' },
  ];
  return <div className="agent-pathways">{pathways.map(({ name, stages, revision }) => (
    <div key={name} className="agent-pathway">
      <b>{name}</b>
      <ol aria-label={name + ' workflow'}>{stages.map((id, index) => {
        const agent = roster.find((item) => item.id === id)!;
        return <li key={id}>{index > 0 && <ArrowRight size={14} aria-hidden="true"/>}
          <Badge tone={agent.tone}>{agent.name}</Badge></li>;
      })}</ol>
      <small><RotateCcw size={13}/>{revision}</small>
    </div>
  ))}</div>;
}

export function AgentRoster({ snapshots }: { snapshots: Snapshot[] }) {
  return <div className="agent-roster">{roster.map(({ id, name, detail, icon: Icon, tone }) => {
    const events = snapshots.flatMap((snapshot) => snapshot.events.filter((event) => event.stage === id));
    const last = events.sort((a, b) => b.at.localeCompare(a.at) || b.seq - a.seq)[0];
    return <article className="agent" key={id}><span className={`tile-icon ${tone}`}><Icon size={19}/></span>
      <div><strong>{name}</strong><small>{detail}</small>{last && <small>{eventSummary(last)}</small>}</div>
      <Badge tone={last?.data.passed === false ? 'danger' : last ? 'success' : 'neutral'}>{last ? 'Reported' : 'Standby'}</Badge>
    </article>;
  })}</div>;
}

export function ReviewList({ snapshot }: { snapshot?: Snapshot }) {
  const reviews = snapshot?.events.filter(({ kind }) => kind === 'validation_completed' || kind === 'revision_requested') ?? [];
  if (!reviews.length) return <Empty>Validation and revision evidence appears here after a proposal.</Empty>;
  return <ol className="review-list">{reviews.map((event) => (
    <li key={event.seq} className={event.data.passed === true ? 'success' : event.data.passed === false ? 'danger' : 'warning'}>
      <b>{event.kind === 'revision_requested' ? 'Revision requested' : `Attempt ${event.attempt} · ${event.data.passed ? 'Passed' : 'Rejected'}`}</b>
      <span>{eventSummary(event)}</span>
      {event.duration_ms != null && <small>{ms(event.duration_ms)}</small>}
    </li>
  ))}</ol>;
}

export function RunList({ runs, onSelect }: { runs: Run[]; onSelect: (run: Run) => void }) {
  if (!runs.length) return <Empty>Launch a workflow to populate the decision log.</Empty>;
  return <ul className="run-list">{runs.map((run) => <li key={run.run_id}><button onClick={() => onSelect(run)}>
    <span className="tile-icon">{run.kind === 'battle' ? <Swords size={17}/> : <Database size={17}/>}</span>
    <span><b>{run.kind === 'battle' ? 'Attack analysis' : 'Village schedule'}</b><small>{run.run_id.slice(0, 8)} · {run.mode === 'fixture' ? 'Training fixture' : run.mode === 'manual' ? 'Confirmed inputs' : 'Gemini'}</small></span>
    <RunBadge run={run}/><ArrowRight size={15} aria-hidden="true"/>
  </button></li>)}</ul>;
}

export function Timeline({ events }: { events: Event[] }) {
  return events.length ? <ol className="timeline">{events.map((event) => (
    <li key={`${event.run_id}:${event.seq}`}>
      <span className={`timeline-dot ${event.data.passed === false ? 'danger' : event.data.passed ? 'success' : ''}`}/>
      <div><strong>{roster.find((agent) => agent.id === event.stage)?.name ?? title(event.stage)} <small>· {title(event.kind)}</small></strong>
        <p>{eventSummary(event)}</p></div>
      <div className="event-meta"><time dateTime={event.at}><Clock size={12}/> {time(event.at)}</time>
        {event.duration_ms != null && <small>{ms(event.duration_ms)}</small>}</div>
    </li>
  ))}</ol> : <Empty>Choose a run with recorded events.</Empty>;
}
