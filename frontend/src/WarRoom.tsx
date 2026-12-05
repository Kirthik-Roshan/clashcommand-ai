import { RecoveryMonitor } from './BattleMemory';
import { ResourceMonitor } from './ResourceMonitor';
import { useId, useRef, useState } from 'react';
import { ArrowDownRight, ArrowUpRight, AudioLines, ChevronDown, Clock, CloudUpload, Crosshair, Eye, FileUp, Frame, Headphones, Play, Radio, ScanLine, Sparkle, ShieldCheck, Smartphone, Swords, Unplug, Volume2, VolumeX, WandSparkles } from 'lucide-react';
import { type AttackPhase, type PointObservation, type Plan, type Snapshot, getError, title } from './api';
import { type Inventory, mirrorUrl, useAndroid, useLiveCoach } from './android';
import { Badge, Empty, ErrorNote, Panel, ReviewList, RunBadge } from './ui';

export type ScoutSource = { file: Blob; url: string; label: string; type: 'upload' | 'android' | 'automatic' };
type Mobile = ReturnType<typeof useAndroid>;

const stateLabels: Record<string, string> = {
  DISCONNECTED: 'Disconnected', CONNECTED: 'Waiting for video', UNKNOWN_SCREEN: 'Screen unconfirmed',
  HOME_VILLAGE: 'Home village', WAR_MAP: 'War map', SCOUTING: 'Scouting',
  WAITING_FOR_STABLE_FRAME: 'Waiting for stable frame', WAITING_FOR_FULL_BASE: 'Confirm full base',
  BASE_CAPTURED: 'Base captured', ANALYZING: 'Scout agents analyzing', STRATEGY_READY: 'Strategy ready',
  WAITING_FOR_BATTLE: 'Waiting for battle HUD', LOCAL_ONLY: 'Local-only',
  BATTLE_ACTIVE: 'Battle active', BATTLE_COMPLETE: 'Battle complete',
};

const phaseTitle: Record<AttackPhase, string> = {
  funnel: 'Build the funnel', entry: 'Open the entry', core: 'Push the main force', cleanup: 'Clean up',
};

function parseInventory(value: string): Record<string, number> {
  const items: Record<string, number> = Object.create(null);
  for (const entry of value.split(/[,\n]/).map((part) => part.trim()).filter(Boolean)) {
    const match = /^([A-Za-z0-9][A-Za-z0-9 .'-]{0,44})\s*[×x:]\s*(\d+)$/i.exec(entry);
    if (!match || Number(match[2]) < 1 || Number(match[2]) > 350) throw new Error('Enter a name and count, for example Dragon × 8.');
    const name = match[1].trim();
    if (Object.hasOwn(items, name)) throw new Error('List each troop or spell only once.');
    items[name] = Number(match[2]);
  }
  return items;
}

export function WarRoom({
  source, snapshot, mobile, onImage, onAnalyze, onCaptured, busy, configured, retry, openLog, scoutImageError,
}: {
  source?: ScoutSource; snapshot?: Snapshot; mobile: Mobile; busy: boolean; configured: boolean | null;
  onImage: (file: Blob, name: string, source: ScoutSource['type']) => void;
  onAnalyze: (file: Blob, inventory: Inventory) => Promise<void>;
  onCaptured: (file: Blob, runId?: string) => Promise<void>;
  retry?: () => void; openLog: () => void; scoutImageError: string;
}) {
  const [troops, setTroops] = useState('');
  const [spells, setSpells] = useState('');
  const [townHall, setTownHall] = useState('');
  const [selected, setSelected] = useState<number>();
  const [strategy, setStrategy] = useState<{ run?: string; index: number }>();
  const [device, setDevice] = useState('');
  const [error, setError] = useState('');
  const [muted, setMuted] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [confirmedImage, setConfirmedImage] = useState<string>();
  const [working, setWorking] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const region = useId();
  const live = useLiveCoach(mobile.session);
  const [showDefenses, setShowDefenses] = useState(false);

  const session = mobile.session;
  const online = session && session.phase !== 'DISCONNECTED';
  const liveFrame = online && session.frame !== null;
  const result = snapshot?.run.result?.kind === 'battle' ? snapshot.run.result : undefined;
  const observations = result?.observations ?? snapshot?.panels.find(({ kind }) => kind === 'observations_recorded')?.data.observations ?? [];
  const runId = snapshot?.run.run_id;
  const strategies = result ? [result.plan, ...(result.alternatives ?? [])] : [];
  const strategyIndex = strategy && strategy.run === runId && strategies[strategy.index] ? strategy.index : 0;
  const approved = strategies[strategyIndex];
  const phase = live.phase || (live.status === 'active' ? 'BATTLE_ACTIVE' : session?.phase ?? 'DISCONNECTED');
  const scoutPhase = busy ? 'ANALYZING' : approved ? 'STRATEGY_READY' : source ? 'BASE_CAPTURED' : session?.phase ?? 'DISCONNECTED';
  const autoSource = source?.type === 'automatic';
  const snapshots = session?.transport === 'snapshots';
  const authorized = mobile.devices.filter(({ state }) => state === 'device');
  const preferredDevice = authorized.find(({ serial }) => serial === device) ?? authorized[0];
  const controlBusy = busy || working;

  const capacity = result?.army_capacity;
  const inventory = () => ({ troops: parseInventory(troops), spells: parseInventory(spells),
    player_town_hall: townHall ? Number(townHall) : undefined });

  async function submit(task: () => Promise<void>) {
    setError(''); setWorking(true); setSelected(undefined);
    try { await task(); }
    catch (failure) { setError(getError(failure)); }
    finally { setWorking(false); }
  }

  function capture(reanalyze = false) {
    if (!confirm) { setError('Confirm that the whole base is visible before capturing.'); return; }
    void submit(async () => {
      const frame = await mobile.capture(inventory(), { reanalyze, analyze: configured === true });
      setConfirm(false);
      await onCaptured(frame.file, frame.runId);
    });
  }

  const upload = (file?: File) => {
    if (!file) return;
    setError('');
    if (!['image/jpeg', 'image/png'].includes(file.type) || !file.size || file.size > 5 * 1024 * 1024) {
      setError('Choose a PNG or JPEG file up to 5 MiB.');
      return;
    }
    setSelected(undefined);
    onImage(file, file.name, 'upload');
  };

  return <div className="war-room">
    <section className="instrument scout-field" aria-labelledby={region + '-scout'}>
      <header className="instrument-head">
        <div className="instrument-title"><Eye aria-hidden="true"/><div><h2 id={region + '-scout'}>Scout Board</h2><p>Enemy base screenshot analysis</p></div></div>
        <Badge tone={approved || configured ? 'success' : 'neutral'}>{source || online ? stateLabels[scoutPhase] : configured ? <><Sparkle size={13} aria-hidden="true"/> AI Ready</> : 'Awaiting capture'}</Badge>
      </header>
      <div className="instrument-body">
        {strategies.length > 1 && <div className="strategy-picker" role="group" aria-label="Attack strategy">
          {strategies.map((plan, index) => <button type="button" className="button strategy-choice" key={index}
            aria-pressed={strategyIndex === index} disabled={live.status !== 'idle'} onClick={() => {
              setStrategy({ run: runId, index }); setSelected(undefined);
            }}>
            <small>{index === 0 ? 'Primary' : 'Alternative ' + index}</small>
            <strong>{plan.strategy?.name ?? 'Attack plan'}</strong>
          </button>)}
        </div>}
        {source ? <ScoutMap source={source} plan={approved} observations={showDefenses ? observations : []}
          selected={selected} select={setSelected} failed={() => setError('This file could not be displayed. Choose another screenshot.')}/>
          : <button type="button" className="viewport viewport-empty board-empty" disabled={controlBusy}
            onClick={() => input.current?.click()} onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => { event.preventDefault(); if (!controlBusy) upload(event.dataTransfer.files[0]); }}>
            <CloudUpload size={58} aria-hidden="true"/>
            <strong>Upload Enemy Base Screenshot</strong>
            <span>Drag &amp; drop an image here or click to browse</span>
            <small>PNG or JPEG · Up to 5 MiB</small>
          </button>}
        {!source && <ul className="scout-stages" aria-label="Scout analysis steps">
          <li><ScanLine/> Detect Buildings</li><li><ShieldCheck/> Identify Threats</li>
          <li><Crosshair/> Find Entry Points</li><li><WandSparkles/> Generate Plan</li>
        </ul>}
        {autoSource && !approved && <label className="check map-option">
          <input type="checkbox" checked={confirmedImage === source.url} onChange={(event) => setConfirmedImage(event.target.checked ? source.url : undefined)}/>
          The full base is visible in this screenshot.
        </label>}
        <div className={source ? 'media-toolbar' : 'upload-input'}>
          {source && <button className="button" onClick={() => input.current?.click()} disabled={controlBusy}><FileUp size={17}/> Upload screenshot</button>}
          <input type="file" hidden ref={input} aria-label="Base screenshot" accept="image/png,image/jpeg"
            onChange={(event) => { upload(event.target.files?.[0]); event.target.value = ''; }}/>
          {source && <button className="button primary" disabled={!configured || controlBusy || (autoSource && confirmedImage !== source.url)}
            onClick={() => void submit(() => onAnalyze(source.file, inventory()))}>
            <Crosshair size={17}/>{busy ? 'Analyzing…' : approved ? 'Analyze again' : 'Analyze screenshot'}</button>}
          {observations.length > 0 && source && <label className="check map-option"><input type="checkbox" checked={showDefenses}
            onChange={(event) => setShowDefenses(event.target.checked)}/> Defenses</label>}
        </div>
        {online && <div className="scout-sync">
          <div className="scout-sync-head"><b><Frame size={17}/> Scout capture</b>
            <label className="check"><input type="checkbox" checked={session.auto} disabled={mobile.changing} onChange={(event) => void mobile.setScouting(event.target.checked)}/> Automatic screenshots</label></div>
          <div className="signal-row">
            <span>Screen <b>{stateLabels[session.screen]}</b></span>
            <span>Frame <b>{!session.frame ? 'Waiting' : session.quality ? 'Clear' : 'Check focus'}</b></span>
            <span>Camera <b>{session.stable ? 'Stable' : 'Moving'}</b></span>
          </div>
          {session.auto && session.screen !== 'SCOUTING' && <p className="small muted">
            {session.ocr ? 'Open the Scout screen in the game to capture automatically.' : 'Local screen recognition is unavailable.'}{' '}
            <button className="text-action" onClick={() => void mobile.setScouting(true, true)} disabled={mobile.changing}>I’m on the Scout screen</button>
          </p>}
          {liveFrame && <div className="capture-confirm">
            <label className="check"><input type="checkbox" checked={confirm} onChange={(event) => setConfirm(event.target.checked)}/>
              The full base is visible in the live preview.</label>
            <div className="toolbar">
              <button className="button primary" onClick={() => capture()} disabled={!confirm || controlBusy}><ScanLine size={17}/>
                {configured ? 'Capture & analyze' : 'Capture image'}</button>
              {session.duplicate && <button className="button" onClick={() => capture(true)} disabled={!confirm || controlBusy}>Reanalyze this base</button>}
            </div>
          </div>}
        </div>}
        {!configured && configured !== null && <p className="media-note"><ShieldCheck size={15}/> Connect Gemini in the local configuration to create attack orders.</p>}
        {(error || scoutImageError) && <ErrorNote message={error || scoutImageError}/>}
        {snapshot?.run.error && <ErrorNote message={snapshot.run.error.message}/>}
        {retry && <button className="button" onClick={retry}>Resume checking this run</button>}
      </div>
    </section>

    <section className="instrument battle-field" aria-labelledby={region + '-live'}>
      <header className="instrument-head">
        <div className="instrument-title"><Radio aria-hidden="true"/><div><h2 id={region + '-live'}>Live Battle</h2>
          <p>Read-only Android mirror for real-time guidance</p></div></div>
        <Badge tone={liveFrame ? 'success' : 'neutral'}>{!liveFrame && <Clock size={13} aria-hidden="true"/>}{liveFrame ? snapshots ? 'USB snapshots' : 'Connected' : online ? 'Connecting' : 'Offline'}</Badge>
      </header>
      <div className="instrument-body">
        <div className={`viewport ${liveFrame ? 'mirror-viewport' : 'viewport-empty phone-preview'}`}>
          {liveFrame ? <img src={mirrorUrl(session.id)} alt={snapshots ? 'Latest Android USB snapshot' : 'Live Android video'} onError={() => setError('The Android mirror stopped receiving video. Reconnect the device.')}/>
            : <><span className="reticle phone-reticle" aria-hidden="true"><Play size={29}/></span>
              {online ? <div><strong>Waiting for video</strong><p>Unlock the phone to start mirroring.</p></div> : <span className="preview-label">Illustrative preview</span>}</>}
        </div>
        {online ? <div className="media-toolbar">
          <button className="button" onClick={() => { live.stop(); setConfirm(false); void mobile.disconnect(); }} disabled={mobile.changing}><Unplug size={16}/> Disconnect</button>
          {live.status === 'idle' ? <button className="button primary" onClick={() => live.start(result ? runId : undefined, strategyIndex)}
            disabled={!liveFrame || !mobile.liveConfigured}><Headphones size={17}/> Start live coaching</button>
            : <button className="button primary" onClick={live.stop}><Headphones size={17}/> Stop coaching</button>}
          <button className="button icon-button" type="button" aria-label={muted ? 'Unmute coaching' : 'Mute coaching'} onClick={() => {
            setMuted(!muted); live.mute(!muted);
          }}>{muted ? <VolumeX size={18}/> : <Volume2 size={18}/>}</button>
        </div> : <div className="media-toolbar device-toolbar">
          {authorized.length > 1 && <select aria-label="Android device" value={preferredDevice?.serial ?? ''}
            onChange={(event) => setDevice(event.target.value)}>
            {authorized.map((item) => <option key={item.serial} value={item.serial}>{item.name} · {item.serial.slice(-6)}</option>)}
          </select>}
          <button className="button primary" disabled={!preferredDevice || mobile.changing || mobile.scanning}
            onClick={() => { if (preferredDevice) void mobile.connect(preferredDevice.serial); }}><Smartphone size={17}/> Connect Android</button>
          <button className="button" onClick={() => void mobile.refreshDevices()} disabled={mobile.scanning}><Unplug size={17}/>{mobile.scanning ? 'Scanning…' : 'Scan USB'}</button>
        </div>}
        {online && session.notice && <p className="media-note" role="status">{session.notice}</p>}
        {online && !mobile.liveConfigured && <p className="media-note"><Headphones size={15}/> Set GEMINI_LIVE_MODEL to enable live coaching.</p>}
        {online && mobile.liveConfigured && live.status === 'idle' && <p className="media-note"><ShieldCheck size={15}/> Coaching shares sampled battle frames with Gemini.</p>}
        {!online && mobile.devices.some(({ state }) => state === 'unauthorized') && <p className="media-note">Approve the USB debugging prompt on your phone, then scan again.</p>}
        {!online && mobile.devices.some(({ state }) => state === 'offline') && <p className="media-note">Android is offline. Unlock it, reconnect the cable, and scan again.</p>}
        {!online && mobile.deviceIssue && <p className="media-note" role="status">{mobile.deviceIssue}</p>}
        {(mobile.error || session?.error) && <ErrorNote message={mobile.error || session?.error || ''}/>}
      </div>
    </section>

    <div className="scout-orders">
      <Panel title="Attack Orders" caption="Army, spells and deployment strategy" icon={<Swords size={21}/>}
        className={!snapshot && !source ? 'orders-preview' : undefined} actions={snapshot && <RunBadge run={snapshot.run}/>}>
        <details className="orders-inventory"><summary><span>Army and spells</span><small>Optional</small><ChevronDown size={16}/></summary>
          <div className="inventory-fields">
            <label>Your Town Hall<select value={townHall} onChange={(event) => setTownHall(event.target.value)}>
              <option value="">Use detected enemy level</option>
              {Array.from({ length: 19 }, (_, index) => index + 1).map((level) => <option key={level} value={level}>{level}</option>)}
            </select></label>
            <label>Troops on hand<input value={troops} maxLength={400} onChange={(event) => setTroops(event.target.value)} placeholder="Dragon × 8, Balloon × 6"/></label>
            <label>Spells on hand<input value={spells} maxLength={300} onChange={(event) => setSpells(event.target.value)} placeholder="Rage × 2, Freeze × 3"/></label>
          </div>
          <p className="small muted">Leave troops blank for a suggested army. Set your own Town Hall if it differs from the enemy's.</p>
        </details>
        {approved && capacity && <div className="strategy-brief">
          <h3>Army composition</h3>
          <p className="small">Enemy Town Hall {capacity.enemy_town_hall ? 'estimated at ' + capacity.enemy_town_hall : 'unknown'}.
            {capacity.max_troop_housing != null && <> {capacity.source === 'reference' ? 'Reference army for' : 'Planning for'} TH {capacity.planning_town_hall}
              {capacity.source === 'enemy' ? ' (same level assumed)' : capacity.source === 'player' ? ' (your selection)' : ''}.</>}
          </p>
          {capacity.max_troop_housing != null && <p className="small"><b>{approved.troop_housing_used != null ?
            approved.troop_housing_used + ' / ' + capacity.max_troop_housing + ' housing used' :
            capacity.max_troop_housing + ' max troop housing'}</b> with maxed Army Camps.</p>}
          {capacity.source === 'reference' && <p className="small muted">Your actual capacity is unknown. Set Your Town Hall before analyzing to check the fit.</p>}
          {Object.keys(approved.army).length > 0 ? <ul className="readout">{Object.entries(approved.army).map(([name, amount]) =>
            <li key={name}><b>{name}</b><span>{amount}</span></li>)}</ul>
            : <p className="small muted">Choose your Town Hall and analyze again for named troops if the level could not be read.</p>}
          {Object.keys(approved.spells).length > 0 && <p className="small">Spells {Object.entries(approved.spells).map(([name, amount]) => amount + ' x ' + name).join(', ')}</p>}
        </div>}
        {approved?.strategy && observations.length === 0 && <p className="small muted">
          Planned from the screenshot. No Scout structure markers were verified for this run.
        </p>}
        {approved?.strategy && <dl className="strategy-brief">
          <div><dt>Approach</dt><dd>{approved.strategy.approach}</dd></div>
          <div><dt>Trade-off</dt><dd>{approved.strategy.tradeoff}</dd></div>
          <div><dt>If the opening fails</dt><dd>{approved.strategy.fallback}</dd></div>
        </dl>}
        {approved && !approved.strategy && <p className="small muted">Analyze again to generate full attack phases and an alternate strategy.</p>}
        {approved ? <OrderList plan={approved} selected={selected} select={setSelected}/>
          : <Empty>{busy ? 'Scout and Tactician are reviewing the captured base.' : 'Analyze a base to get an entry point, deployment order, and spell cues.'}</Empty>}
        {snapshot && <details className="review-details"><summary>Scout, Tactician, Critic & Chief review</summary>
          {snapshot.panels.some(({ stage }) => stage === 'scout') && <p className="small muted">{observations.length} visible structure candidates</p>}
          <ReviewList snapshot={snapshot}/>
          <button className="text-action" onClick={openLog}>Open operation log <ArrowUpRight size={15}/></button>
        </details>}
      </Panel>
    </div>

    <Panel title="Gemini Live Callouts" caption="Conversational advice during the battle." icon={<Sparkle size={21}/>} className="live-callouts" actions={<Badge tone={live.status === 'active' ? 'success' : 'neutral'}>{live.status !== 'active' && <Clock size={13} aria-hidden="true"/>}{live.status === 'connecting' ? 'Connecting' : stateLabels[phase]}</Badge>}>
      {live.error && <ErrorNote message={live.error}/>}
      {live.captions.length ? <ol className="caption-list" role="log">{live.captions.map((line) =>
        <li key={line.id}><WandSparkles size={15}/><span>{line.text}</span>{line.latency !== null && <small title="Elapsed from frame capture to first caption">{line.latency} ms</small>}</li>)}</ol>
        : <div className="callout-idle"><AudioLines size={32} aria-hidden="true"/><p>{live.status === 'active' ? 'Listening for a change on the battlefield.' : 'Start coaching when your attack begins.'}</p></div>}
    </Panel>
    <RecoveryMonitor recovery={live.recovery}/>
    <ResourceMonitor data={live.resources} mode={live.samplingMode} setMode={live.setSamplingMode} running={live.status !== 'idle'}/>
  </div>;
}

function ScoutMap({ source, plan, observations, selected, select, failed }: {
  source: ScoutSource; plan?: Plan; observations: PointObservation[]; selected?: number; select: (id: number) => void; failed: () => void;
}) {
  const points = plan?.orders ?? [];
  const firstDeployment = points.find(({ kind }) => kind === 'deploy');
  const marker = (x: number, y: number) => ({ left: `${x * 100}%`, top: `${y * 100}%` });
  return <figure className="scout-map">
    <div className="scout-image"><img src={source.url} alt="Selected enemy base screenshot" onError={failed}/>
      {plan && <div className="map-annotations">
        {firstDeployment && <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          <line x1={plan.entry.x * 100} y1={plan.entry.y * 100}
            x2={firstDeployment.position.x * 100} y2={firstDeployment.position.y * 100}
            stroke="#f4bc52" strokeWidth="2.5" vectorEffect="non-scaling-stroke" strokeDasharray="6 5"/>
        </svg>}
        <button className="map-pin entry-pin" type="button" style={marker(plan.entry.x, plan.entry.y)}
          aria-label="Recommended entry" aria-pressed={selected === -1} onClick={() => select(-1)}><ArrowDownRight size={17}/></button>
        {points.map((order, index) => <button type="button" key={index} className={`map-pin ${order.kind}-pin`}
          style={marker(order.position.x, order.position.y)} title={order.cue} onClick={() => select(index)}
          aria-label={`${title(order.kind)} order ${index + 1}`} aria-pressed={selected === index}>{index + 1}</button>)}
        {observations.flatMap((observation) => observation.position ? [<span key={observation.id} className="defense-pin"
          title={observation.building_id ? title(observation.building_id) : 'Uncertain structure'}
          style={marker(observation.position.x, observation.position.y)}/>] : [])}
      </div>}
    </div>
    <figcaption><span>{source.type === 'android' ? 'Android capture' : source.type === 'automatic' ? 'Automatic Scout screenshot' : 'Uploaded screenshot'} <span aria-hidden="true">·</span> {source.label}</span>
      {plan && <span className="map-key"><i/> Entry & deployment <b/> Spell</span>}</figcaption>
  </figure>;
}

function OrderList({ plan, selected, select }: { plan: Plan; selected?: number; select: (id: number) => void }) {
  return <ol className="battle-orders">
    <li><button type="button" className="order-item" aria-pressed={selected === -1} onClick={() => select(-1)}>
      <span className="order-stamp"><ArrowDownRight size={18}/></span><span><b>Entry point</b><small>Start at the marked edge after verifying the deployment boundary.</small></span>
    </button></li>
    {(plan.orders ?? []).map((order, index) => <li key={index}>
      {order.phase && order.phase !== plan.orders?.[index - 1]?.phase && <h3 className="order-phase">{phaseTitle[order.phase]}</h3>}
      <button type="button"
      className="order-item" aria-pressed={selected === index} onClick={() => select(index)}>
      <span className={`order-stamp ${order.kind}`}>{index + 1}</span><span>
        <b>{order.unit ? `${order.quantity} × ${order.unit}` : order.kind === 'spell' ? 'Spell placement' : 'Troop deployment'}</b>
        <small>{order.cue}</small></span>
      {order.after_seconds !== null && <Badge tone="gold">~{order.after_seconds}s in</Badge>}
    </button></li>)}
  </ol>;
}
