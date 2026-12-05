import { useEffect, useState, type FormEvent } from 'react';
import { CalendarClock, Camera, Plus, Trash2 } from 'lucide-react';
import {
  api, getError, title, villageResources, type ConfirmedUpgrade, type VillagePlanningInput,
  type VillageReading, type VillageResource, type VillageSuggestion, type VillageUpgradeKind,
} from './api';
import { ErrorNote, Panel } from './ui';

type Draft = Pick<ConfirmedUpgrade, 'name' | 'kind' | 'resource'> & {
  id: string; level: string; cost: string; days: string; hours: string; minutes: string;
};
const kinds: VillageUpgradeKind[] = ['building', 'hero', 'research'];

export function HomeVillage({ busy, plan }: { busy: boolean; plan: (input: VillagePlanningInput) => Promise<void> }) {
  const [image, setImage] = useState<File>();
  const [preview, setPreview] = useState<string>();
  const [reading, setReading] = useState<VillageReading>();
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState('');
  const [balances, setBalances] = useState<Partial<Record<VillageResource, string>>>({});
  const [builders, setBuilders] = useState('');
  const [lab, setLab] = useState(false);
  const [cwl, setCwl] = useState(false);
  const [rows, setRows] = useState<Draft[]>([]);
  const locked = busy || scanning;

  useEffect(() => {
    if (!image) return;
    const url = URL.createObjectURL(image);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [image]);

  async function analyze() {
    if (!image) return;
    setError(''); setScanning(true);
    try {
      const result = await api<VillageReading>('/villages/analyze', 'POST', image, undefined, 22000);
      setReading(result);
      setBalances(Object.fromEntries(Object.entries(result.balances).map(([resource, value]) => [resource, String(value)])));
      setBuilders(result.free_builders == null ? '' : String(result.free_builders));
    } catch (failure) { setError(getError(failure)); }
    finally { setScanning(false); }
  }

  function add(suggestion?: VillageSuggestion) {
    setRows((current) => [...current, {
      id: crypto.randomUUID(), name: suggestion?.name ?? '', kind: suggestion?.kind ?? 'building',
      resource: suggestion?.kind === 'hero' ? 'dark-elixir' : 'gold', cost: '', level: '',
      days: '', hours: '', minutes: '',
    }]);
  }

  function update(id: string, value: Partial<Draft>) {
    setRows((current) => current.map((row) => row.id === id ? { ...row, ...value } : row));
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const confirmedBalances = Object.fromEntries(villageResources.flatMap((key) => balances[key]
      ? [[key, Number(balances[key])]] : []));
    const upgrades = rows.map(({ name, kind, level, resource, cost, days, hours, minutes }) => ({
      name, kind, resource, level: Number(level), cost: Number(cost),
      duration_minutes: Number(days) * 1440 + Number(hours) * 60 + Number(minutes),
    }));
    if (upgrades.some(({ duration_minutes }) => duration_minutes < 1 || duration_minutes > 43200)) {
      setError('Enter a duration between one minute and 30 days for each upgrade.');
      return;
    }
    setError('');
    void plan({ balances: confirmedBalances, free_builders: Number(builders), lab_ready: lab, cwl, upgrades });
  }

  return <Panel title="Home Village" caption="Read your base and build an upgrade schedule" icon={<Camera/>}>
    <div className="stack">
      <label>Home-base screenshot<input type="file" accept="image/png,image/jpeg" disabled={locked} onChange={(event) => {
        const file = event.currentTarget.files?.[0];
        if (!file) return;
        setError(''); setReading(undefined); setPreview(undefined);
        setBalances({}); setBuilders(''); setLab(false); setRows([]);
        if (!['image/png', 'image/jpeg'].includes(file.type) || file.size > 5 * 1024 * 1024) {
          setImage(undefined); setError('Choose a PNG or JPEG of at most 5 MiB.');
          return;
        }
        setImage(file);
      }}/></label>
      {preview && <img className="village-preview" src={preview} alt="Uploaded Home Village"/>}
      <button type="button" className="button" disabled={!image || locked} onClick={() => void analyze()}>
        <Camera size={17}/>{scanning ? 'Reading screenshot…' : 'Analyze village'}
      </button>
      {reading && <section className="stack" aria-label="Upgrade priorities">
        <div><h3>Upgrade priorities</h3><p className="small muted">Town Hall {reading.town_hall ?? 'unknown'}. Confirm each upgrade is offered in-game.</p></div>
        {reading.suggestions.length ? <ol className="village-priorities">
          {reading.suggestions.map((item, index) => <li key={index}>
            <div><b>{item.name}</b><p className="small muted">{item.reason}</p>
              {cwl && item.kind === 'hero' && <p className="small">Schedule around league week.</p>}</div>
            <button type="button" className="button" aria-label={`Add ${item.name} upgrade`} onClick={() => add(item)}
              disabled={locked || rows.length >= 12 || rows.some((row) => row.name === item.name && row.kind === item.kind)}>Add</button>
          </li>)}
        </ol> : <p className="small muted">Add upgrades from your in-game upgrade list.</p>}
      </section>}
      <form className="stack" onSubmit={submit}>
        <fieldset disabled={locked}>
          <legend>Planning inputs</legend>
          <label className="check"><input type="checkbox" checked={cwl} onChange={(event) => setCwl(event.target.checked)}/> Participating in Clan War League</label>
          {cwl && <p className="small muted">Protect heroes on days 1–10 UTC each month. Check the exact dates in your clan’s league screen.</p>}
          <p className="small muted">Verify screenshot readings and copy each cost and timer from an available in-game upgrade.</p>
          <div className="form-grid">
            {villageResources.map((resource) => <label key={resource}>{title(resource)}
              <input type="number" min={0} placeholder="Unknown" value={balances[resource] ?? ''}
                onChange={(event) => setBalances({ ...balances, [resource]: event.target.value })}/>
            </label>)}
            <label>Free builders<input type="number" min={0} max={6} required placeholder="Unknown"
              value={builders} onChange={(event) => setBuilders(event.target.value)}/></label>
            <label className="check"><input type="checkbox" checked={lab} onChange={(event) => setLab(event.target.checked)}/> Laboratory available</label>
          </div>
          {rows.map((row, index) => <fieldset className="village-upgrade" key={row.id}>
            <legend>Upgrade {index + 1}</legend>
            <div className="form-grid">
              <label>Target<input required maxLength={48} value={row.name} onChange={(event) => update(row.id, { name: event.target.value })}/></label>
              <label>Category<select value={row.kind} onChange={(event) => update(row.id, { kind: event.target.value as VillageUpgradeKind })}>
                {kinds.map((kind) => <option key={kind} value={kind}>{title(kind)}</option>)}
              </select></label>
              <label>Current level<input type="number" min={1} max={200} required value={row.level}
                onChange={(event) => update(row.id, { level: event.target.value })}/></label>
              <label>Resource<select value={row.resource} onChange={(event) => update(row.id, { resource: event.target.value as VillageResource })}>
                {villageResources.map((resource) => <option key={resource} value={resource}>{title(resource)}</option>)}
              </select></label>
              <label>Cost<input type="number" min={1} max={100_000_000} required value={row.cost}
                onChange={(event) => update(row.id, { cost: event.target.value })}/></label>
            </div>
            <div className="form-grid village-duration">
              {(['days', 'hours', 'minutes'] as const).map((part, unit) => <label key={part}>{title(part)}
                <input type="number" min={0} max={[30, 23, 59][unit]} placeholder="0" value={row[part]}
                  onChange={(event) => update(row.id, { [part]: event.target.value })}/>
              </label>)}
            </div>
            <button type="button" className="text-action" aria-label={`Remove upgrade ${index + 1}`}
              onClick={() => setRows((current) => current.filter(({ id }) => id !== row.id))}><Trash2 size={16}/> Remove</button>
          </fieldset>)}
          <button type="button" className="button" disabled={rows.length >= 12} onClick={() => add()}><Plus size={17}/> Add upgrade manually</button>
        </fieldset>
        <button className="button primary" disabled={locked || !rows.length}><CalendarClock size={17}/>Plan confirmed upgrades</button>
      </form>
      {error && <ErrorNote message={error}/>}
    </div>
  </Panel>;
}
