import { defineConfig } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';

const repo = resolve(import.meta.dirname, '..');
const local = resolve(repo, '.local');
mkdirSync(local, { recursive: true });
const python = process.env.CLASH_E2E_PYTHON ?? resolve(repo, process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python');
const port = 8327;

export default defineConfig({
  testDir: 'tests', workers: 1,
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    channel: process.env.CLASH_E2E_CHANNEL || undefined,
    viewport: { width: 1440, height: 960 },
    trace: 'retain-on-failure',
  },
  outputDir: resolve(local, 'e2e-results'),
  webServer: {
    cwd: repo,
    command: `"${python}" -m uvicorn backend.app.main:app --host 127.0.0.1 --port ${port}`,
    url: `http://127.0.0.1:${port}/api/v1/health`,
    env: {
      CLASH_DB_PATH: resolve(local, `e2e-${Date.now()}.sqlite3`),
      GEMINI_API_KEY: '', GOOGLE_API_KEY: '', GEMINI_MODEL: '',
    },
  },
});
