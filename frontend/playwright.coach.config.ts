import { defineConfig, devices } from '@playwright/test'
export default defineConfig({
  testDir: './content-e2e', testMatch: 'coach.spec.ts', workers: 1, timeout: 60000,
  use: { baseURL: 'http://127.0.0.1:3017', ...devices['Desktop Chrome'], channel: 'chrome', screenshot: 'only-on-failure', trace: 'retain-on-failure' },
  webServer: { command: './node_modules/.bin/vite --host 127.0.0.1 --port 3017', url: 'http://127.0.0.1:3017', reuseExistingServer: false,
    env: { VITE_API_BASE_URL: '/api/v1', VITE_DEV_PROXY_TARGET: 'http://127.0.0.1:8017' } }, reporter: 'list',
})
