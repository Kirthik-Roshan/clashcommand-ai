import { Gauge } from 'lucide-react';
import { type ResourceTelemetry, type SamplingMode } from './android';
import { Badge, Panel } from './ui';

export function ResourceMonitor({ data, mode, setMode, running }: {
  data?: ResourceTelemetry; mode: SamplingMode; setMode: (mode: SamplingMode) => void; running: boolean;
}) {
  const usage = data?.usage;
  const actual = usage?.actual;
  const budget = data?.budget;
  const remaining = budget && data ? Math.max(0, budget - data.used) : undefined;
  const number = (value?: number | null) => value == null ? '?' : value.toLocaleString();
  const cloud = running && data?.operating === 'cloud';
  const cost = usage?.cost == null ? '?' : '$' + usage.cost.toFixed(5);

  return <Panel title="AI Resource Monitor" icon={<Gauge size={19}/>} className="resource-monitor"
    actions={<Badge tone={cloud ? 'success' : 'neutral'}>{cloud ? 'Cloud' : 'Local-only'}</Badge>}>
    <div className="resource-toolbar">
      <label>Cloud sampling <select aria-label="Cloud sampling" disabled={running} value={mode} onChange={(event) => setMode(event.target.value as SamplingMode)}>
        <option value="adaptive">Adaptive</option><option value="fixed">Fixed ? 1 FPS</option>
      </select></label>
      {running && <small>Stop coaching to change mode.</small>}
    </div>
    {data?.reason && <p className="small muted" role="status">{data.reason}</p>}
    <dl className="resource-metrics">
      <div><dt>Cloud FPS ? last 5s</dt><dd>{running ? number(data?.fps) : '?'}</dd></div>
      <div><dt>Sent / skipped</dt><dd>{number(data?.transmitted)} / {number(data?.skipped)}</dd></div>
      <div><dt>Actual input / output</dt><dd>{number(actual?.input)} / {number(actual?.output)}</dd></div>
      <div><dt>Estimated visual tokens</dt><dd>{number(usage?.estimated_visual)}</dd></div>
      <div><dt>Rate limiter</dt><dd>{data ? data.limiter + ' ? ' + data.rate_events + ' events' : '?'}</dd></div>
      <div><dt>Estimated cost</dt><dd>{cost}</dd></div>
    </dl>
    {budget && data ? <div className="resource-budget">
      <label>Battle budget ? {number(remaining)} of {number(budget)} tokens left
        <progress aria-label="Battle budget utilization" max={budget} value={Math.min(budget, data.used)}/></label>
    </div> : <p className="small muted">{data ? 'Battle budget is unconfigured.' : 'Metrics appear when coaching connects.'}</p>}
    {data && <p className="small resource-comparison">Fixed {number(data.baseline)} ? Adaptive {number(data.adaptive)}
      {data.reduction != null && <> ? {number(Math.round(data.reduction))}% frame reduction</>}</p>}
    {data && <details className="small">
      <summary>Usage details</summary>
      <p>Captured {number(data.captured)} ? Estimated unreported tokens {number(usage?.estimated)}</p>
      <p>Reported video {number(actual?.video)} ? audio {number(actual?.audio)} ? total {number(actual?.total)}</p>
      <p>Live connections {number(usage?.requests)} ? turns {number(usage?.turns)} ? latency {number(usage?.latency_ms)} ms</p>
      {Object.entries(data.rest).map(([model, r]) => <p key={model}>{model} ? {r.requests} REST requests ? {number(r.actual.total)} reported tokens ? {r.estimated} estimated</p>)}
    </details>}
  </Panel>;
}
