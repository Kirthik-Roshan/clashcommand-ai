import { expect, test } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';

const captures = resolve(import.meta.dirname, '..', '..', '.local', 'screenshots');
mkdirSync(captures, { recursive: true });

test('guided demo shows real strategy correction, tactical reaction, and village conflict', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('response', (response) => { if (response.status() >= 400) errors.push(response.url()); });
  await page.goto('/');
  await expect(page.getByText('API connected')).toBeVisible();
  await page.screenshot({ path: resolve(captures, 'command-center.png') });
  await page.getByRole('button', { name: 'Start guided demo' }).click();
  await expect(page.getByText('11 slots requested. The player snapshot allows 10.')).toBeVisible();
  await expect(page.getByText('Attempt 2 · Passed')).toBeVisible();
  await expect(page.getByText('10 × Demo Troop')).toBeVisible();
  await expect(page.getByText('Chief Reviewer approved', { exact: false })).toBeVisible();
  const map = page.locator('.map-frame');
  const marker = page.getByRole('button', { name: 'Observation 1: Demo Defense' });
  const assertMarker = async () => {
    const mapBounds = (await map.boundingBox())!;
    const markerBounds = (await marker.boundingBox())!;
    expect((markerBounds.x + markerBounds.width / 2 - mapBounds.x) / mapBounds.width).toBeCloseTo(.72, 2);
    expect((markerBounds.y + markerBounds.height / 2 - mapBounds.y) / mapBounds.height).toBeCloseTo(.35, 2);
  };
  await assertMarker();
  await marker.click();
  await expect(page.getByText('Demo Defense · 90% reported confidence', { exact: false })).toBeVisible();
  await page.screenshot({ path: resolve(captures, 'war-room.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await assertMarker();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await page.screenshot({ path: resolve(captures, 'war-room-mobile.png'), fullPage: true });
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.getByRole('button', { name: 'Open Simulation Lab' }).click();
  await page.getByRole('button', { name: 'Advance 5s' }).click();
  await expect(page.getByText('Hero ability activated. Recovered to 80% HP.')).toBeVisible();
  await expect(page.getByText('Spent', { exact: true })).toBeVisible();
  await expect(page.locator('.stats').getByText(/\d+\.\d+ ms/)).toBeVisible();
  await page.screenshot({ path: resolve(captures, 'simulation-lab.png'), fullPage: true });
  await page.getByRole('button', { name: 'Advance 5s' }).click();
  await expect(page.getByText('20s remaining')).toBeVisible();
  await expect(page.getByText('Hero ability activated. Recovered to 80% HP.')).toHaveCount(1);
  await page.getByRole('button', { name: 'Open Village Planner' }).click();
  await expect(page.getByText('Hero needed during war')).toBeVisible();
  await expect(page.getByText('Attempt 2 · Passed')).toBeVisible();
  await page.screenshot({ path: resolve(captures, 'village-planner.png'), fullPage: true });
  await page.getByRole('button', { name: 'Open Agent Command' }).click();
  await expect(page.getByText('WAR_HERO_UNAVAILABLE', { exact: false }).first()).toBeVisible();
  await page.getByLabel('Agent', { exact: true }).selectOption('reviewer');
  await expect(page.locator('.timeline').getByText('Deterministic checks passed')).toBeVisible();
  await page.screenshot({ path: resolve(captures, 'agent-command.png'), fullPage: true });
  expect(errors).toEqual([]);
});

test('screenshot preview and missing credentials leave the training workflow available', async ({ page }) => {
  await page.goto('/#/attack');
  await page.getByRole('button', { name: 'Screenshot', exact: true }).click();
  await expect(page.getByText('Gemini setup is required', { exact: false })).toBeVisible();
  await page.getByLabel('Base screenshot').setInputFiles({
    name: 'test.png',
    mimeType: 'image/png',
    buffer: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aQ4sAAAAASUVORK5CYII=', 'base64'),
  });
  await expect(page.getByRole('img', { name: 'Selected enemy base screenshot' })).toBeVisible();
  const rejected = page.waitForResponse((response) => response.url().endsWith('/api/v1/runs') && response.status() === 503);
  await page.getByRole('button', { name: 'Analyze screenshot' }).click();
  await rejected;
  await expect(page.getByRole('alert').getByText('Set GEMINI_API_KEY', { exact: false })).toBeVisible();
  await page.getByRole('button', { name: 'Training base', exact: true }).click();
  await page.getByRole('button', { name: 'Analyze training base' }).click();
  await expect(page.getByText('10 × Demo Troop')).toBeVisible();
});

test('recorded gameplay produces local observations and measured playback processing', async ({ page }) => {
  await page.goto('/#/monitor');
  await page.getByRole('button', { name: 'Load training clip' }).click();
  const video = page.getByLabel('Gameplay playback');
  await expect(video).toBeVisible();
  await video.evaluate((media: HTMLVideoElement) => media.play());
  await expect(page.getByText('Samples received')).toBeVisible();
  await expect(page.getByText('Significant frame change', { exact: false }).first()).toBeVisible({ timeout: 12000 });
  await expect(page.locator('.stats').getByText(/\d+\.\d+ ms/)).toBeVisible();
  await page.screenshot({ path: resolve(captures, 'battle-monitor.png'), fullPage: true });
  await page.getByRole('button', { name: 'Close source' }).click();
  await expect(video).toHaveCount(0);
});

test('edited village inputs are revalidated and plans remain inspectable after reload', async ({ page }) => {
  await page.goto('/#/village');
  await page.getByLabel('Edit training inputs').check();
  await page.getByLabel('War status').selectOption('none');
  await page.getByLabel('Gold', { exact: true }).fill('400');
  await page.getByRole('button', { name: 'Plan upgrades' }).click();
  await expect(page.locator('.schedule').getByText('Demo Hero 02')).toBeVisible();
  await page.reload();
  await page.getByRole('link', { name: 'Agent Command' }).click();
  await page.getByRole('button', { name: /Village schedule/ }).first().click();
  await expect(page.locator('.timeline').getByText('Deterministic checks passed')).toBeVisible();
});
