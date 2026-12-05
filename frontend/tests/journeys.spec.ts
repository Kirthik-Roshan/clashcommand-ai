import { expect, test } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';

const captures = resolve(import.meta.dirname, '..', '..', '.local', 'screenshots');
const replay = resolve(import.meta.dirname, 'fixtures', 'recorded-frame-change.mp4');
mkdirSync(captures, { recursive: true });

const tiny = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aQ4sAAAAASUVORK5CYII=', 'base64');
const mockResult = {
  run: { run_id: 'test-scout', kind: 'battle', mode: 'gemini', status: 'approved',
    input: { id: 'profile-01', version: 1, catalog_version: 'declared-inventory-v1' }, error: null,
    result: { kind: 'battle', advisory: true, observations: [], plan: { army: {}, spells: {}, hero_ids: [],
      strategy: { name: 'West funnel', approach: 'Clear the west edge before entering.', tradeoff: 'Longer path into the core.', fallback: 'Save the cleanup group if the core stalls.' },
      entry: { x: .2, y: .83 }, callouts: [], orders: [
        { kind: 'deploy', position: { x: .37, y: .57 }, after_seconds: 5, unit: null, quantity: null, cue: 'Deploy on the open flank.' },
        { kind: 'spell', position: { x: .56, y: .46 }, after_seconds: 24, unit: null, quantity: null, cue: 'Commit a spell when the group reaches the core.' },
      ] }, alternatives: [{ army: {}, spells: {}, hero_ids: [], entry: { x: .8, y: .68 }, callouts: [],
        strategy: { name: 'East pressure', approach: 'Open the attack from the east.', tradeoff: 'Narrower entry.', fallback: 'Hold the main force until the outer buildings fall.' },
        orders: [{ kind: 'deploy', phase: 'funnel', position: { x: .79, y: .6 }, after_seconds: 0, unit: null, quantity: null, cue: 'Clear the east edge.' }],
      }] } },
  panel_events: [], activity: { next_after: 0, events: [] },
};

test('War Room opens directly with one scout field and one live field at desktop and phone widths', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'War Room', level: 1 })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Scout Board' })).toHaveCount(1);
  await expect(page.getByRole('heading', { name: 'Live Battle' })).toHaveCount(1);
  await expect(page.getByRole('navigation', { name: 'Quick navigation' }).getByRole('link', { name: 'Open War Room' }))
    .toHaveAttribute('aria-current', 'page');
  await expect(page.getByText('Siege of Ember Pass')).toHaveCount(0);
  await expect(page.getByText('API connected')).toBeVisible();
  await page.screenshot({ path: resolve(captures, 'war-room-field-manual.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  const scout = await page.getByRole('region', { name: 'Scout Board' }).boundingBox();
  const live = await page.getByRole('region', { name: 'Live Battle' }).boundingBox();
  expect(scout!.y).toBeLessThan(live!.y);
  await page.screenshot({ path: resolve(captures, 'war-room-field-manual-mobile.png'), fullPage: true });
  const droppedImage = await page.evaluateHandle((bytes) => {
    const data = new DataTransfer();
    data.items.add(new File([new Uint8Array(bytes)], 'dropped.png', { type: 'image/png' }));
    return data;
  }, [...tiny]);
  await page.getByRole('button', { name: /Upload Enemy Base Screenshot/ }).dispatchEvent('drop', { dataTransfer: droppedImage });
  await expect(page.getByRole('img', { name: 'Selected enemy base screenshot' })).toBeVisible();
  expect(errors).toEqual([]);
});

test('Scan USB reports an empty scan and recognizes a phone after authorization', async ({ page }) => {
  let devices: { serial: string; state: string; name: string }[] = [];
  await page.route('**/api/v1/mobile/devices', (route) => route.fulfill({
    json: { devices, error: null, scout_configured: false, live_configured: false },
  }));
  await page.goto('/');
  await expect(page.getByRole('status').getByText('No Android device found.', { exact: false })).toBeVisible();
  const connect = page.getByRole('button', { name: 'Connect Android' });
  await expect(connect).toBeDisabled();
  devices = [{ serial: 'test-serial', state: 'unauthorized', name: 'Test phone' }];
  await page.getByRole('button', { name: 'Scan USB' }).click();
  await expect(page.getByText('Approve the USB debugging prompt', { exact: false })).toBeVisible();
  await expect(connect).toBeDisabled();
  devices[0].state = 'device';
  await page.getByRole('button', { name: 'Scan USB' }).click();
  await expect(connect).toBeEnabled();
});

test('screenshot upload sends advisory request and placement stays aligned on resize', async ({ page }) => {
  await page.route('**/api/v1/resource-usage', (route) => route.fulfill({ json: {
    limiter: ['ready', 0], rest: { 'test-scout': { requests: 2, turns: 2, actual: { input: 80, output: 12 },
      estimated_visual: 0, estimated: 0, latency_ms: 11, cost: null } },
  } }));
  await page.route('**/api/v1/config', (route) => route.fulfill({ json: { gemini_configured: true } }));
  await page.route('**/api/v1/runs', async (route) => {
    if (route.request().method() !== 'POST') return route.continue();
    expect(route.request().postData()).toContain('"strategy":"advisory"');
    expect(route.request().postData()).toContain('Dragon');
    await route.fulfill({ status: 202, json: { run_id: 'test-scout' } });
  });
  await page.route('**/api/v1/runs/test-scout/dashboard*', (route) => route.fulfill({ json: mockResult }));
  await page.goto('/');
  const chooser = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: /Upload Enemy Base Screenshot/ }).click();
  await (await chooser).setFiles({ name: 'test.png', mimeType: 'image/png', buffer: tiny });
  await expect(page.getByRole('img', { name: 'Selected enemy base screenshot' })).toBeVisible();
  await page.getByText('Army and spells', { exact: true }).click();
  await page.getByLabel('Troops on hand').fill('Dragon x 4');
  await page.getByRole('button', { name: 'Analyze screenshot' }).click();
  await expect(page.getByText('Strategy ready')).toBeVisible();
  await expect(page.getByText('80 / 12', { exact: true })).toBeVisible();
  await expect(page.getByText('~24s in')).toBeVisible();

  const map = page.locator('.scout-image');
  const marker = page.getByRole('button', { name: 'Spell order 2' });
  const aligned = async () => {
    const [frame, pin] = await Promise.all([map.boundingBox(), marker.boundingBox()]);
    expect((pin!.x + pin!.width / 2 - frame!.x) / frame!.width).toBeCloseTo(.56, 2);
    expect((pin!.y + pin!.height / 2 - frame!.y) / frame!.height).toBeCloseTo(.46, 2);
  };
  await aligned();
  await page.setViewportSize({ width: 390, height: 844 });
  await aligned();
  await marker.click();
  await expect(page.getByRole('button', { name: /Spell placement/ })).toHaveAttribute('aria-pressed', 'true');
  await page.getByRole('button', { name: /East pressure/ }).click();
  await expect(page.getByText('Open the attack from the east.')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Build the funnel' })).toBeVisible();
  await expect(marker).toHaveCount(0);
  await expect(page.locator('.entry-pin')).toHaveCSS('left', /px/);
  await expect(page.locator('.entry-pin')).toHaveAttribute('style', /left: 80%/);
});

test('Android preview, automatic local screenshot, callouts and disconnect share the War Room', async ({ page }) => {
  let automatic = true;
  let connected = false;
  let scoutFrame: number | null = null;
  let analysisRequests = 0;
  const state = () => ({ id: 'android-test', auto: automatic, ocr: true, error: null, phase: !connected ? 'DISCONNECTED'
    : scoutFrame ? 'BASE_CAPTURED' : 'SCOUTING', screen: 'SCOUTING', frame: 36, stable: true, auto_snapshot: scoutFrame,
    transport: 'video', notice: null, quality: true, duplicate: false, width: 1280, height: 720 });
  await page.route('**/api/v1/config', (route) => route.fulfill({ json: { gemini_configured: true } }));
  await page.route('**/api/v1/mobile/devices', (route) => route.fulfill({
    json: { devices: [{ serial: 'mock-android', state: 'device', name: 'Test Android' }], error: null, scout_configured: true, live_configured: true },
  }));
  await page.route('**/api/v1/mobile/sessions', (route) => { connected = true; return route.fulfill({ status: 201, json: state() }); });
  await page.route('**/api/v1/mobile/sessions/android-test', (route) => {
    if (route.request().method() === 'DELETE') { connected = false; return route.fulfill({ status: 204 }); }
    return route.fulfill({ json: state() });
  });
  await page.route('**/api/v1/mobile/sessions/android-test/scouting', (route) => {
    automatic = route.request().postDataJSON().automatic;
    return route.fulfill({ json: state() });
  });
  await page.route('**/api/v1/mobile/sessions/android-test/video', (route) => route.fulfill({ contentType: 'image/png', body: tiny }));
  await page.route('**/api/v1/mobile/sessions/android-test/scout-image/36', (route) => route.fulfill({ contentType: 'image/png', body: tiny }));
  await page.route('**/api/v1/runs', async (route) => {
    if (route.request().method() !== 'POST') return route.continue();
    analysisRequests += 1;
    expect(route.request().postData()).toContain('"strategy":"advisory"');
    await route.fulfill({ status: 202, json: { run_id: 'test-scout' } });
  });
  await page.route('**/api/v1/runs/test-scout/dashboard*', (route) => route.fulfill({ json: mockResult }));
  await page.routeWebSocket('**/api/v1/mobile/sessions/android-test/coach*', (socket) => {
    expect(new URL(socket.url()).searchParams.get('mode')).toBe('fixed');
    expect(new URL(socket.url()).searchParams.get('strategy_index')).toBe('1');
    socket.send(JSON.stringify({ type: 'status', phase: 'BATTLE_ACTIVE', message: 'Connected' }));
    socket.send(JSON.stringify({ type: 'resources', mode: 'fixed', operating: 'cloud', reason: null, fps: 1,
      captured: 20, transmitted: 10, skipped: 10, baseline: 10, adaptive: 4, reduction: 60, budget: 2000,
      used: 400, limiter: 'ready', rate_events: 0, rest: {}, usage: { actual: { input: 300, output: 100 },
        estimated: 0, estimated_visual: 0, requests: 1, turns: 1, latency_ms: 56, cost: null } }));
    socket.send(JSON.stringify({ type: 'caption', text: 'The right flank is opening.', latency_ms: 12 }));
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Connect Android' }).click();
  await expect(page.getByRole('img', { name: 'Live Android video' })).toBeVisible();
  await expect(page.getByLabel('Automatic screenshots')).toBeChecked();
  await expect(page.getByRole('img', { name: 'Selected enemy base screenshot' })).toHaveCount(0);
  scoutFrame = 36;
  await expect(page.getByRole('img', { name: 'Selected enemy base screenshot' })).toHaveCount(1);
  await expect(page.getByText('Automatic Scout screenshot')).toBeVisible();
  expect(analysisRequests).toBe(0);
  await expect(page.getByRole('button', { name: 'Analyze screenshot' })).toBeDisabled();
  await page.getByLabel('The full base is visible in this screenshot.').check();
  await page.getByRole('button', { name: 'Analyze screenshot' }).click();
  await expect(page.getByRole('button', { name: 'Recommended entry' })).toBeVisible();
  await page.getByLabel('Cloud sampling', { exact: true }).selectOption('fixed');
  await page.getByRole('button', { name: /East pressure/ }).click();
  await page.getByRole('button', { name: 'Start live coaching' }).click();
  await expect(page.getByRole('heading', { name: 'AI Resource Monitor' })).toBeVisible();
  await expect(page.getByText('60% frame reduction', { exact: false })).toBeVisible();
  await expect(page.getByRole('progressbar', { name: 'Battle budget utilization' })).toHaveAttribute('value', '400');
  await expect(page.getByRole('log').getByText('The right flank is opening.')).toBeVisible();
  await page.getByRole('button', { name: 'Disconnect' }).click();
  await expect(page.getByRole('img', { name: 'Live Android video' })).toHaveCount(0);
  await expect(page.getByText('Disconnected', { exact: true })).toBeVisible();
  await expect(page.getByRole('img', { name: 'Selected enemy base screenshot' })).toHaveCount(1);
});

test('recorded playback produces local frame observations', async ({ page }) => {
  await page.goto('/#/monitor');
  await page.getByLabel('Gameplay recording').setInputFiles(replay);
  const video = page.getByLabel('Gameplay playback');
  await expect(video).toBeVisible();
  await video.evaluate((media: HTMLVideoElement) => media.play());
  await expect(page.getByText('Samples received')).toBeVisible();
  await expect(page.getByText('Significant frame change', { exact: false }).first()).toBeVisible({ timeout: 12000 });
  await page.getByRole('button', { name: 'Close source' }).click();
  await expect(video).toHaveCount(0);
});

test('village analytics and simulation still operate without a training battle entry point', async ({ page }) => {
  await page.goto('/#/village');
  const navigation = page.getByRole('navigation', { name: 'Workspace navigation' });
  await page.getByText('Open training setup').click();
  await page.getByRole('button', { name: 'Plan upgrades' }).click();
  await expect(page.getByText('Hero needed during war')).toBeVisible();
  await navigation.getByRole('link', { name: 'Operations Log' }).click();
  await page.getByRole('button', { name: /Village schedule/ }).first().click();
  await expect(page.locator('.timeline').getByText('Deterministic checks passed')).toBeVisible();
  await navigation.getByRole('link', { name: 'Simulation' }).click();
  await page.getByRole('button', { name: 'Start scenario' }).click();
  await page.getByRole('button', { name: 'Advance 5s' }).click();
  await expect(page.getByText('Hero ability activated. Recovered to 80% HP.')).toBeVisible();
  await expect(page.getByText(/Reaction policy passed/)).toBeVisible();
  await page.getByRole('combobox', { name: 'Scenario', exact: true }).selectOption('sustained-pressure');
  await page.getByRole('button', { name: 'Reset scenario' }).click();
  await page.getByRole('button', { name: 'Cast demo spell (1)' }).click();
  await expect(page.getByText(/Critic passed/)).toBeVisible();
  await expect(page.getByText('Active revision 1')).toBeVisible();
  await navigation.getByRole('link', { name: 'Battle Intelligence' }).click();
  await expect(page.getByRole('heading', { name: 'Battle history' })).toBeVisible();
  await page.getByText(/Synthetic simulation ?/).first().click();
  const review = page.locator('details[open]');
  await review.getByRole('textbox', { name: 'Player feedback' }).fill('Hold the spell at the opening.');
  await review.getByRole('button', { name: 'Save feedback' }).click();
  await expect(review.getByRole('button', { name: 'Save feedback' })).toBeDisabled();
});

test('Home Village screenshot priorities feed the confirmed CWL schedule', async ({ page }) => {
  await page.route('**/api/v1/villages/analyze', (route) => {
    expect(route.request().headers()['content-type']).toBe('image/png');
    return route.fulfill({ json: { town_hall: 13, free_builders: 1, balances: { 'dark-elixir': 200000 },
      suggestions: [{ name: 'Archer Queen', kind: 'hero', reason: 'Improve wall-break support.' }] } });
  });
  await page.goto('/#/village');
  await page.getByLabel('Home-base screenshot').setInputFiles({ name: 'village.png', mimeType: 'image/png', buffer: tiny });
  await page.getByRole('button', { name: 'Analyze village' }).click();
  await expect(page.getByText('Town Hall 13', { exact: false })).toBeVisible();
  await page.getByLabel('Participating in Clan War League').check();
  await page.getByRole('button', { name: 'Add Archer Queen upgrade' }).click();
  const upgrade = page.getByRole('group', { name: 'Upgrade 1' });
  await upgrade.getByLabel('Current level').fill('50');
  await upgrade.getByLabel('Cost').fill('100000');
  await upgrade.getByLabel('Hours').fill('2');
  await page.getByRole('button', { name: 'Plan confirmed upgrades' }).click();
  await expect(page.locator('.schedule').getByText('Archer Queen', { exact: true })).toBeVisible();
  await expect(page.getByText('Amber marks estimated CWL protection.')).toBeVisible();
});
