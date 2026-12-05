import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

const workspaces = [
  ['attack', 'War Room'],
  ['village', 'Village'],
  ['activity', 'Operations Log'],
  ['monitor', 'Replay'],
  ['memory', 'Battle Intelligence'],
  ['simulation', 'Simulation'],
] as const;

for (const [route, title] of workspaces) {
  test(`${title} passes automated WCAG 2.2 AA checks`, async ({ page }) => {
    await page.goto('/#/' + route);
    await expect(page.getByRole('heading', { name: title, level: 1 })).toBeVisible();
    await expect(page.getByText('API connected')).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const report = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze();
    expect(report.violations.map(({ id, nodes }) => ({ id, targets: nodes.map(({ target }) => target) }))).toEqual([]);
  });
}

test('keyboard users can bypass navigation and follow workspace changes', async ({ page }) => {
  const response = await page.goto('/');
  const policy = response?.headers()['content-security-policy'];
  expect(policy).toContain("script-src 'self'");
  expect(policy).toContain("frame-ancestors 'none'");
  await page.keyboard.press('Tab');
  await expect(page.getByRole('link', { name: 'Skip to workspace' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('main')).toBeFocused();
  await expect(page).toHaveURL(/\/$/);
  const village = page.getByRole('navigation', { name: 'Workspace navigation' }).getByRole('link', { name: 'Village' });
  await village.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Village', level: 1 })).toBeFocused();
  await expect(village).toHaveAttribute('aria-current', 'page');
});
