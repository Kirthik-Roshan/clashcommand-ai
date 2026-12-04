import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { ArrowUpRight, Crosshair, FileImage, ScanLine, ShieldCheck, Swords } from 'lucide-react';
import { type Mode, type Plan, type Point, type PointObservation, type Profile, type Snapshot, api, getError, title } from './api';
import { Badge, Empty, ErrorNote, Panel, ReviewList, RunBadge } from './ui';

export type BattleInput = { mode: Mode; file?: File; cloudStrategy?: boolean; profile?: Profile };

export function Blueprint({ image, observations, plan, alternate, imageError }: {
  image?: string; observations: PointObservation[]; plan?: Plan; alternate?: Point | null; imageError: () => void;
}) {
  const [selected, setSelected] = useState<string>();
  const visible = observations.filter(({ position }) => position !== null);
  const active = visible.find(({ id }) => selected === id);
  const deploy = plan?.callouts.find(({ kind, position }) => kind === 'deploy' && position)?.position;
  return <>
    <div className="map-frame">
      {image ? <img src={image} onError={imageError} alt="Selected enemy base screenshot"/> : <svg width="900" height="460" viewBox="0 0 900 460" className="terrain" role="img" aria-label="Map of the synthetic Ember Pass base">
        <defs>
          <pattern id="field-grid" width="30" height="30" patternUnits="userSpaceOnUse"><path d="M30 0H0V30" fill="none" stroke="#536448" strokeOpacity=".68"/></pattern>
          <pattern id="wall-grid" width="10" height="10" patternUnits="userSpaceOnUse"><path d="M0 0H10V10" fill="none" stroke="#4d5445" strokeWidth="2"/></pattern>
          <radialGradient id="field-light"><stop stopColor="#485437"/><stop offset="1" stopColor="#222f25"/></radialGradient>
        </defs>
        <path fill="url(#field-light)" d="M0 0H900V460H0Z"/><path fill="url(#field-grid)" d="M0 0H900V460H0Z"/>
        <g fill="#20291e" stroke="#6d795a" strokeWidth="9"><path d="M230 52H677V375H230Z M330 110H580V320H330Z M400 164H507V264H400Z"/><path d="M230 220H330M580 220H677"/></g>
        <g fill="url(#wall-grid)" opacity=".3"><path d="M230 52H677V375H230Z"/></g>
        {[[268,87],[631,87],[268,332],[631,332],[373,142],[544,142],[373,294],[544,294],[648,161],[301,264]].map(([x,y],index) =>
          <g key={x + '-' + y} transform={`translate(${x},${y})`}><rect x="-19" y="-16" width="38" height="32" rx="3" fill="#171d17" stroke="#8d8468"/>
            <rect x="-12" y="-10" width="24" height="20" rx="2" fill={index % 2 ? '#7e694a' : '#5d5441'}/><path d="M-10 -8H10M-10 8H10" stroke="#b09868" opacity=".8"/></g>
        )}
        <path d="M424 244V186L454 166L482 186V244Z" fill="#766143" stroke="#c29d64" strokeWidth="3"/><path d="M439 244V219H467V244" fill="#2a2c21"/>
        <g fill="#4b5d3c" opacity=".7">{[[67,96],[110,110],[93,53],[795,340],[820,365],[848,324],[752,68],[782,80],[112,379],[81,394]].map(([x,y]) => <circle key={x} cx={x} cy={y} r="25"/>)}</g>
      </svg>}
      <div className="map-layer">
        {plan && deploy && <svg aria-hidden="true" viewBox="0 0 100 100" preserveAspectRatio="none">
          <line x1={plan.entry.x * 100} y1={plan.entry.y * 100} x2={deploy.x * 100} y2={deploy.y * 100} stroke="#e1b66d" strokeWidth="2" vectorEffect="non-scaling-stroke" strokeDasharray="5 5"/>
        </svg>}
        {visible.map((item, index) => item.position && <button key={item.id} type="button"
          aria-label={`Observation ${index + 1}: ${item.building_id ? title(item.building_id) : 'Uncertain structure'}`}
          aria-pressed={selected === item.id} className={`map-marker ${item.building_id ? 'observation' : 'uncertain'}`}
          style={{ left: (item.position.x * 100) + '%', top: (item.position.y * 100) + '%' }}
          onClick={() => setSelected(selected === item.id ? undefined : item.id)}>{index + 1}</button>)}
        {plan && <span className="map-marker entry" title="Recommended entry"
          style={{ left: (plan.entry.x * 100) + '%', top: (plan.entry.y * 100) + '%' }}><ArrowUpRight size={17}/></span>}
        {alternate && <span className="map-marker alternate" title="Alternate training entry"
          style={{ left: (alternate.x * 100) + '%', top: (alternate.y * 100) + '%' }}><ArrowUpRight size={15}/></span>}
      </div>
      <span className="map-label">{image ? 'PLAYER SCREENSHOT' : 'EMBER PASS · TRAINING MAP'}</span>
    </div>
    {active && <p className="map-detail" role="status">{active.building_id ? title(active.building_id) : 'Uncertain structure'} · {Math.round(active.confidence * 100)}% reported confidence · {title(active.source)}</p>}
    <div className="legend"><span className="blue">● Observation candidate</span><span className="purple">◌ Uncertain</span><span className="gold">◆ Proposed entry</span>{alternate && <span className="success">◈ Alternate entry</span>}</div>
  </>;
}

export function WarRoom({ snapshot, run, image, configured, busy, retry, locked, lastMode, navigate }: {
  snapshot?: Snapshot; run: (input: BattleInput) => Promise<void>; image?: string;
  configured: boolean | null; busy: boolean; retry?: () => void; locked: boolean; lastMode?: Mode;
  navigate: () => void;
}) {
  const [mode, setMode] = useState<Mode>(lastMode ?? 'fixture');
  const [file, setFile] = useState<File>();
  const [preview, setPreview] = useState<string>();
  const [error, setError] = useState('');
  const [capacity, setCapacity] = useState(10);
  const [spellCapacity, setSpellCapacity] = useState(2);
  const [unlock, setUnlock] = useState(true);
  const [hero, setHero] = useState(true);
  const [cloud, setCloud] = useState(false);
  const [custom, setCustom] = useState(false);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    if (!file) { setPreview(undefined); return; }
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);
  useEffect(() => { if (lastMode) setMode(lastMode); }, [lastMode]);

  const [submittedFile, setSubmittedFile] = useState<File>();
  const match = snapshot?.run.mode === mode && (mode === 'fixture' || !file || file === submittedFile);
  const active = match ? snapshot : undefined;
  const result = active?.run.result?.kind === 'battle' ? active.run.result : undefined;
  const observations = result?.observations ?? active?.panels.find(({ kind }) => kind === 'observations_recorded')?.data.observations ?? [];
  const img = mode === 'gemini' ? preview || image : undefined;
  const awaitingHistoricalImage = mode === 'gemini' && active && !img;
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError('');
    if (mode === 'gemini' && !file) { setError('Choose a PNG or JPEG screenshot.'); return; }
    setCreating(true);
    try {
      const profile = custom ? await api<Profile>('/demo/profiles', 'POST', {
        troop_capacity: capacity, spell_capacity: spellCapacity, troop_unlocked: unlock, hero_available: hero,
      }) : undefined;
      setSubmittedFile(file);
      await run({ mode, file, cloudStrategy: cloud, profile });
    } catch (failure) { setError(getError(failure)); }
    finally { setCreating(false); }
  };
  const invalidImage = () => setError('This file could not be previewed. Choose a valid PNG or JPEG.');
  return <div className="two-col">
    <Panel title="Attack blueprint" caption={mode === 'fixture' ? 'Illustrated base from the synthetic training scenario' : 'Coordinates are relative to the original screenshot'}
      icon={<Crosshair/>} actions={<RunBadge run={active?.run}/>}>
      {awaitingHistoricalImage ? <Empty>Reload the original image locally to place the saved observations.</Empty>
        : mode === 'gemini' && !img ? <Empty>Choose an enemy base screenshot to preview the blueprint.</Empty>
        : <Blueprint image={img} observations={observations} plan={result?.plan} alternate={result?.alternate_entry} imageError={invalidImage}/>}
      {active?.run.error && <ErrorNote message={active.run.error.message}/>}
      {busy && <div className="progress-line" role="status">Tracking the analysis…</div>}
      {retry && <button className="button" onClick={retry}>Reload analysis progress</button>}
    </Panel>

    <div className="stack">
      <Panel title="Scouting setup" icon={<ScanLine/>} actions={<Badge tone={mode === 'fixture' ? 'gold' : 'purple'}>{mode === 'fixture' ? 'Offline' : 'Gemini'}</Badge>}>
        <form className="stack" onSubmit={submit}>
          <fieldset disabled={locked || busy || creating}>
            <legend>Observation source</legend>
            <div className="switcher"><button type="button" aria-pressed={mode === 'fixture'} onClick={() => setMode('fixture')}>Training base</button>
              <button type="button" aria-pressed={mode === 'gemini'} onClick={() => setMode('gemini')}>Screenshot</button></div>
            {mode === 'gemini' && <>
              <label className="file-box"><FileImage size={22}/><span><b>{file?.name || 'Choose a base screenshot'}</b><small>PNG or JPEG · up to 5 MiB</small></span>
                <input type="file" aria-label="Base screenshot" accept="image/png,image/jpeg" onChange={(event) => {
                  const next = event.currentTarget.files?.[0];
                  if (!next || !['image/png', 'image/jpeg'].includes(next.type) || !next.size || next.size > 5 * 1024 * 1024) {
                    setError('Choose a PNG or JPEG file up to 5 MiB.'); event.currentTarget.value = ''; setFile(undefined); return;
                  }
                  setError(''); setFile(next);
                }}/>
              </label>
              {configured === false && <p className="note warning">Gemini setup is required to analyze a screenshot. Training mode is available offline.</p>}
              <label className="check"><input type="checkbox" checked={cloud} onChange={(event) => setCloud(event.target.checked)}/> Ask Gemini to draft the training strategy</label>
              <small>The API sends the screenshot to Gemini when you run analysis. The army uses synthetic catalog entries.</small>
            </>}
            <details className="options"><summary>Demo player profile</summary>
              <label className="check"><input type="checkbox" checked={custom} onChange={(event) => setCustom(event.target.checked)}/> Customize training capabilities</label>
              {custom ? <div className="form-grid">
                <label>Army capacity<input type="number" min="1" max="100" required value={capacity} onChange={(event) => setCapacity(event.target.valueAsNumber || 0)}/></label>
                <label>Spell capacity<input type="number" min="0" max="100" required value={spellCapacity} onChange={(event) => setSpellCapacity(event.target.valueAsNumber || 0)}/></label>
                <label className="check"><input type="checkbox" checked={unlock} onChange={(event) => setUnlock(event.target.checked)}/> Demo troop unlocked</label>
                <label className="check"><input type="checkbox" checked={hero} onChange={(event) => setHero(event.target.checked)}/> Demo hero available</label>
              </div> : <p className="muted">Fixture profile · 10 army slots · 2 spell slots</p>}
            </details>
          </fieldset>
          {error && <ErrorNote message={error}/>}
          <button className="button primary" disabled={busy || locked || creating}><Crosshair size={17}/>{busy || creating ? 'Analyzing…' : mode === 'gemini' ? 'Analyze screenshot' : 'Analyze training base'}</button>
        </form>
      </Panel>

      <Panel title="Scout intelligence" caption="Source and confidence are reported per candidate." icon={<ScanLine/>}>
        {observations.length ? <ul className="readout">{observations.map((item) => <li key={item.id}>
          <strong>{item.building_id ? title(item.building_id) : 'Uncertain structure'}</strong><span>{title(item.source)} · {Math.round(item.confidence * 100)}%{!item.position && ' · No coordinates'}</span>
        </li>)}</ul> : <Empty>Structure candidates appear after Scout completes.</Empty>}
      </Panel>
    </div>
    <Panel title="Approved strategy" icon={<Swords/>} actions={result && <Badge tone="success">Validated loadout</Badge>}>
      {result ? <Strategy plan={result.plan}/> : <Empty>Launch the analysis to get an army and deployment blueprint.</Empty>}
      {result?.contingency && <p className="note success">A local hero policy is available in Simulation Lab at {result.contingency.hp_threshold}% HP.</p>}
      {result && <p className="muted small">Review structure candidates in the map. The alternate entry uses the same checked loadout.</p>}
    </Panel>
    <Panel title="Critic & Chief review" icon={<ShieldCheck/>} actions={active && <button className="text-action" onClick={navigate}>Open agent log <ArrowUpRight size={14}/></button>}>
      <ReviewList snapshot={active}/>
      {result && <p className="note success">Chief Reviewer approved the proposal after deterministic checks.</p>}
    </Panel>

  </div>;
}

function Strategy({ plan }: { plan: Plan }) {
  const loadout = (items: Record<string, number>) => Object.entries(items).map(([name, count]) => `${count} × ${title(name)}`).join(', ');
  const metrics: [string, ReactNode][] = [
    ['Army', loadout(plan.army)], ['Spells', loadout(plan.spells) || 'None recommended'],
    ['Heroes', plan.hero_ids.map(title).join(', ') || 'None recommended'],
  ];
  return <><dl className="stats three">{metrics.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
    <ol className="strategy">{plan.callouts.map((callout, index) => <li key={index}><Badge tone={callout.kind === 'threat' ? 'warning' : 'gold'}>{title(callout.kind)}</Badge>{callout.text}</li>)}</ol></>;
}
