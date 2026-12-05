export type Point = { x: number; y: number }
type Input = { id: string; version: number }
export type RunKind = 'battle' | 'village'
export type Mode = 'fixture' | 'gemini' | 'manual'
export type Phase = 'queued' | 'running' | 'approved' | 'rejected' | 'needs_input' | 'failed'
export type PointObservation = {
  id: string; building_id: string | null; position: Point | null; confidence: number; source: 'fixture' | 'model';
}
export type AttackPhase = 'funnel' | 'entry' | 'core' | 'cleanup';
export type TacticalOrder = { kind: 'deploy' | 'spell'; phase?: AttackPhase | null; position: Point; after_seconds: number | null;
  cue: string; unit: string | null; quantity: number | null };
export type Plan = {
  army: Record<string, number>; spells: Record<string, number>; hero_ids: string[]; entry: Point;
  orders?: TacticalOrder[];
  troop_housing_used?: number | null;
  strategy?: { name: string; approach: string; tradeoff: string; fallback: string } | null;
  callouts: { kind: string; text: string; position: Point | null; evidence_ids: string[] }[];
}
export type Interval = { start: string; end: string }
export type Upgrade = Interval & { upgrade_id: string; slot_id: string; cost: Record<string, number> }
export type Schedule = { scheduled: Upgrade[]; deferred: { upgrade_id: string; reason_code: string }[] }
export type Policy = { id: string; actor_id: string; hp_threshold: number };
export type ArmyCapacity = { enemy_town_hall: number | null; planning_town_hall: number | null;
  max_troop_housing: number | null; source: 'player' | 'enemy' | 'reference' | 'unknown' };
export type BattleResult = { kind: 'battle'; plan: Plan; observations: PointObservation[]; alternate_entry?: Point | null; alternatives?: Plan[]; army_capacity?: ArmyCapacity | null; contingency?: Policy | null }
export type VillageResult = { kind: 'village'; plan: Schedule }
export type Run = {
  run_id: string; kind: RunKind; mode: Mode; status: Phase; input: Input & { catalog_version: string };
  result: BattleResult | VillageResult | null; error: { code: string; message: string } | null;
}
export type Event = {
  run_id: string; seq: number; at: string; stage: string; kind: string;
  attempt: number | null; duration_ms: number | null;
  data: {
    source?: string; observations?: PointObservation[]; passed?: boolean; tool?: string; code?: string;
    issues?: { code: string; message: string }[]; issue_codes?: string[]; status?: string;
  };
}
type Dashboard = { run: Run; panel_events: Event[]; activity: { next_after: number; events: Event[] } }
export type Snapshot = { run: Run; panels: Event[]; events: Event[] }
export type Profile = Input & {
  troop_capacity: number; spell_capacity: number; available_hero_ids: string[]; troop_levels: Record<string, number>;
}
export type Village = Input & {
  as_of: string; balances: Record<string, number>; slots: { id: string; kind: 'builder' | 'lab'; available_at: string }[];
  candidate_ids: string[]; required_hero_ids: string[];
  war_status: 'unknown' | 'none' | 'scheduled'; war_window: Interval | null;
  cwl_windows?: Interval[]; upgrade_names?: Record<string, string>;
}
export const villageResources = ['gold', 'elixir', 'dark-elixir'] as const;
export type VillageResource = typeof villageResources[number];
export type VillageUpgradeKind = 'building' | 'hero' | 'research';
export type VillageSuggestion = { name: string; kind: VillageUpgradeKind; reason: string };
export type VillageReading = { town_hall: number | null; free_builders: number | null;
  balances: Partial<Record<VillageResource, number>>; suggestions: VillageSuggestion[] };
export type ConfirmedUpgrade = { name: string; kind: VillageUpgradeKind; level: number;
  resource: VillageResource; cost: number; duration_minutes: number };
export type VillagePlanningInput = { balances: Partial<Record<VillageResource, number>>; free_builders: number;
  lab_ready: boolean; cwl: boolean; upgrades: ConfirmedUpgrade[] };
export type Simulation = {
  recovery?: import('./BattleMemory').RecoveryView;
  field: { id: string; role: 'hero' | 'troop' | 'defense'; hp: number; position: Point }[];
  policy?: Policy | null;
  decision?: { outcome: string; policy_id: string; trigger_event_id: string } | null;
  scenario_id: string; finished: boolean; decision_ms: number | null;
  state: { id: string; version: number; tick: number; remaining_seconds: number;
    actors: Record<string, { hp: number; ability_available: boolean }>; inventory: Record<string, number> };
  events: { id: string; kind: 'timer_changed' | 'hero_hp_low' | 'trap_triggered' | 'spell_cast'; value: number; at: string }[];
  actions: { kind: 'use_ability'; actor_id: string; policy_id: string; trigger_event_id: string }[];
}

export class ApiError extends Error {
  constructor(message: string, readonly code: string, readonly status: number) { super(message) }
}

export async function api<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal, timeout = 12000): Promise<T> {
  const form = body instanceof FormData;
  const image = body instanceof Blob;
  const response = await fetch('/api/v1' + path, {
    method, signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(timeout)]) : AbortSignal.timeout(timeout),
    headers: image ? { 'Content-Type': body.type } : body !== undefined && !form ? { 'Content-Type': 'application/json' } : undefined,
    body: form || image ? body : body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    const message = typeof detail === 'string' ? detail : Array.isArray(detail)
      ? detail.map((item) => item.msg).join('; ') : detail?.message;
    throw new ApiError(message || detail?.code || `The API returned HTTP ${response.status}.`, detail?.code || '', response.status);
  }
  if (response.status === 204) return undefined as T;
  return response.json();
}

export const terminal = (status: Phase) => status !== 'queued' && status !== 'running';
export const reference = ({ id, version }: Input) => ({ id, version });

export async function followRun(id: string, publish: (snapshot: Snapshot) => void, signal?: AbortSignal) {
  let cursor = 0;
  const events: Event[] = [];
  const deadline = performance.now() + 150000;
  while (performance.now() < deadline) {
    signal?.throwIfAborted();
    const dashboard = await api<Dashboard>(`/runs/${id}/dashboard?after=${cursor}&limit=100`, 'GET', undefined, signal);
    cursor = dashboard.activity.next_after;
    events.push(...dashboard.activity.events);
    publish({ run: dashboard.run, panels: dashboard.panel_events, events: [...events] });
    if (dashboard.activity.events.length === 100) continue;
    if (terminal(dashboard.run.status)) return;
    await new Promise((resolve) => window.setTimeout(resolve, 350));
  }
  throw new Error('The run is taking longer than expected. Reload its progress to continue tracking it.');
}

export const title = (value: string) => value.replaceAll(/[-_]/g, ' ').replaceAll(/\b[a-z]/g, (letter) => letter.toUpperCase());
export const ms = (value: number) => `${value.toFixed(value < 1 ? 3 : 1)} ms`;
export const time = (value: string) => new Date(value).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
export const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
export const getError = (error: unknown) => error instanceof Error ? error.message : 'The request failed.';
