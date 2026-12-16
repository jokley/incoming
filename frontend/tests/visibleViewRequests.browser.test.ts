import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import type { AddressInfo } from 'node:net';
import { test } from 'node:test';
import { chromium } from 'playwright';
import { createServer } from 'vite';

test('lists and analytics request only visible data and respect event switches', async t => {
  const root = fileURLToPath(new URL('../', import.meta.url));
  const vite = await createServer({
    root, configFile: root + 'vite.config.ts', envFile: false, base: '/',
    define: { 'import.meta.env.VITE_API_URL': JSON.stringify('/api') },
    cacheDir: await mkdtemp(tmpdir() + '/incoming-view-requests-'),
    optimizeDeps: { include: ['react', 'react-dom', 'react-dom/client', 'react-router', 'recharts', '@mui/material',
      '@radix-ui/react-tooltip', '@radix-ui/react-popover', '@radix-ui/react-dialog'] },
    server: { host: '127.0.0.1', port: 0, open: false, hmr: false, ws: false },
  });
  t.after(() => vite.close());
  await vite.listen();
  const origin = 'http://127.0.0.1:' + (vite.httpServer!.address() as AddressInfo).port;
  const browser = await chromium.launch({ headless: true,
    ...(existsSync('/usr/bin/chromium') ? { executablePath: '/usr/bin/chromium' } : {}) });
  t.after(() => browser.close());
  const page = await browser.newPage();
  await page.clock.install();
  const reads: { path: string; event: string }[] = [];
  const events = ['1', '2'].map(id => ({
    id, name: 'Test ' + id, active: true, year: 2027, canRead: true, canWrite: true, planningPeriods: [],
  }));
  let hotelRevision = 1;
  let failRoster = false;
  await page.route('**/api/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.slice(4);
    const event = request.headers()['x-championship-event-id'] || '1';
    if (['/hotels', '/athletes', '/events', '/room-bookings/grouped', '/fis/official-quotas'].includes(path))
      reads.push({ path, event });
    const data: Record<string, unknown> = {
      '/auth/me': { username: 'test', groups: ['incoming-admin'], permissions: ['*'] },
      '/active-event-context': { events, selectedEventId: '1', switchingAllowed: true },
      '/hotels': [{ id: 'h', name: `Hotel ${event} v${hotelRevision}`, roomInventories: [] }],
    };
    await route.fulfill({ status: failRoster && path === '/athletes' ? 503 : 200, json: data[path] ?? [] });
  });
  const paths = () => reads.splice(0).map(read => read.path).sort();

  await page.goto(origin + '/lists?entity=contingents');
  await page.getByRole('heading', { name: 'Kontingente', exact: true }).waitFor();
  assert.deepEqual(paths(), ['/hotels']);
  await page.clock.fastForward(1000);
  hotelRevision = 2;
  const refresh = page.waitForResponse('**/api/hotels');
  await page.evaluate(() => {
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('focus'));
  });
  await refresh;
  await page.getByRole('tab', { name: 'Hotels', exact: true }).click();
  await page.getByText('Hotel 1 v2', { exact: true }).waitFor();
  assert.deepEqual(paths(), ['/hotels', '/room-bookings/grouped']);
  await page.getByRole('tab', { name: 'Personen', exact: true }).click();
  await page.getByRole('heading', { name: 'Personen', exact: true }).waitFor();
  assert.deepEqual(paths(), ['/athletes', '/fis/official-quotas']);

  await page.getByLabel('Aktive Veranstaltung').selectOption('2');
  await page.waitForURL(origin + '/');
  await page.getByRole('link', { name: 'Übersichten', exact: true }).click();
  await page.getByRole('tab', { name: 'Hotels', exact: true }).click();
  await page.getByText('Hotel 2 v2', { exact: true }).waitFor();
  assert.ok(reads.length > 0 && reads.every(read => read.event === '2'));

  reads.length = 0;
  await page.goto(origin + '/analytics?view=hotels');
  await page.getByRole('heading', { name: 'Hotelrisiken', exact: true }).waitFor();
  assert.deepEqual(paths(), ['/hotels', '/room-bookings/grouped']);
  const bookingPoll = page.waitForResponse('**/api/room-bookings/grouped?*');
  await page.clock.fastForward(31_000);
  await bookingPoll;
  assert.deepEqual(paths(), ['/room-bookings/grouped']);
  await page.evaluate(() => Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' }));
  await page.clock.fastForward(31_000);
  assert.deepEqual(paths(), []);

  failRoster = true;
  await page.goto(origin + '/analytics');
  await page.getByText('Analytics-Daten konnten nicht geladen werden.', { exact: true }).waitFor();
  assert.equal(await page.getByText('Kontingentverlauf', { exact: true }).count(), 0);
});
