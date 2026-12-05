import { useEffect, useState } from 'react';
import { Gauge } from 'lucide-react';
import { type ResourceTelemetry, type SamplingMode } from './android';
import { api } from './api';
import { Badge, Panel } from './ui';

type RestUsage = { rest: ResourceTelemetry['rest']; limiter: [string, number] | null };
const number = (value?: number | null) => value == null ? 'Unavailable' : value.toLocaleString();
const cost = (value?: number | null) => value == null ? 'Unavailable' : '$' + value.toFixed(5);

export function ResourceMonitor({ data, mode, setMode, running }: {
  data?: ResourceTelemetry; mode: SamplingMode; setMode: (mode: SamplingMode) => void; running: boolean;
}) {
  const [rest, setRest] = useState<RestUsage>();
  const [unavailable, setUnavailable] = useState(false);

  useEffect(() => {
    const request = new AbortController();
    let timer: number;
    async function refresh() {
      try {
        setRest(await api<RestUsage>('/resource-usage', 'GET', undefined, request.signal));
        setUnavailable(false);
      } catch {
        if (!request.signal.aborted) setUnavailable(true);
      } finally {
        if (!request.signal.aborted) timer = window.setTimeout(() => void refresh(), 4000);
      }
    }
    void refresh();
    return () => { request.abort(); window.clearTimeout(timer); };
  }, []);

  const usage = data?.usage;
  const actual = usage?.actual;
  const budget = data?.budget;
  const remaining = budget && data ? Math.max(0, budget - data.used) : undefined;
  const cloud = running && data?.operating === 'cloud';
  const restModels = Object.entries(rest?.rest ?? data?.rest ?? {});

  return <Panel title="AI Resource Monitor" icon={<Gauge size={19}/>} className="resource-monitor"
    actions={<Badge tone={cloud ? 'success' : 'neutral'}>{cloud ? 'Cloud' : 'Local-only'}</Badge>}>
    <h3>Scout and Tactician</h3>
    <p className="small muted">{unavailable ? 'Could not refresh REST usage.' :
      !rest ? 'Loading REST usage.' : !rest.limiter ? 'Gemini scouting is not configured.' :
      'REST limiter ' + rest.limiter[0] + ' | ' + rest.limiter[1] + ' limit events'}</p>
    {restModels.length ? restModels.map(([model, r]) => <div key={model}>
      <b>{model}</b>
      <dl className="resource-metrics">
        <div><dt>REST requests / responses</dt><dd>{r.requests} / {r.turns}</dd></div>
        <div><dt>Reported input / output</dt><dd>{number(r.actual.input)} / {number(r.actual.output)}</dd></div>
        <div><dt>Estimated visual tokens</dt><dd>{r.turns ? number(r.estimated_visual) : 'Unavailable'}</dd></div>
        <div><dt>Latest response latency</dt><dd>{r.latency_ms == null ? 'Unavailable' : number(r.latency_ms) + ' ms'}</dd></div>
        <div><dt>Estimated cost</dt><dd>{cost(r.cost)}</dd></div>
      </dl>
    </div>) : rest && !unavailable && <p className="small muted">No Scout or Tactician requests in this server session.</p>}
    <h3>Live coaching</h3>
    <div className="resource-toolbar">
      <label>Cloud sampling <select aria-label="Cloud sampling" disabled={running} value={mode} onChange={(event) => setMode(event.target.value as SamplingMode)}>
        <option value="adaptive">Adaptive</option><option value="fixed">Fixed (1 FPS)</option>
      </select></label>
      {running && <small>Stop coaching to change mode.</small>}
    </div>
    {data?.reason && <p className="small muted" role="status">{data.reason}</p>}
    {!data ? <p className="small muted">{running ? 'Waiting for live telemetry.' : 'Start coaching to see frame and Live usage.'}</p> : <>
      <dl className="resource-metrics">
        <div><dt>Cloud FPS over the last 5s</dt><dd>{running ? number(data.fps) : 'Stopped'}</dd></div>
        <div><dt>Sent / skipped</dt><dd>{number(data.transmitted)} / {number(data.skipped)}</dd></div>
        <div><dt>Reported input / output</dt><dd>{number(actual?.input)} / {number(actual?.output)}</dd></div>
        <div><dt>Estimated visual tokens</dt><dd>{number(usage?.estimated_visual)}</dd></div>
        <div><dt>Rate limiter</dt><dd>{data.limiter} | {data.rate_events} events</dd></div>
        <div><dt>Estimated cost</dt><dd>{cost(usage?.cost)}</dd></div>
      </dl>
      {budget ? <div className="resource-budget">
        <label>Battle budget | {number(remaining)} of {number(budget)} tokens left
          <progress aria-label="Battle budget utilization" max={budget} value={Math.min(budget, data.used)}/></label>
      </div> : <p className="small muted">Battle budget is unconfigured.</p>}
      <p className="small resource-comparison">Fixed {number(data.baseline)} | Adaptive {number(data.adaptive)}
        {data.reduction != null && <> | {number(Math.round(data.reduction))}% frame reduction</>}</p>
      <details className="small">
        <summary>Usage details</summary>
        <p>Captured {number(data.captured)} | Estimated unreported tokens {number(usage?.estimated)}</p>
        <p>Reported video {number(actual?.video)} | audio {number(actual?.audio)} | total {number(actual?.total)}</p>
        <p>Live connections {number(usage?.requests)} | turns {number(usage?.turns)} | latency {number(usage?.latency_ms)} ms</p>
      </details>
    </>}
  </Panel>;
}
