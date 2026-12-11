import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { AddressInfo } from 'node:net';
import { chromium } from 'playwright';
import { createServer } from 'vite';

test('nation overview supports direct work on desktop and compact screens', async t => {
  const root = fileURLToPath(new URL('../', import.meta.url));
  const cacheDir = await mkdtemp(join(tmpdir(), 'incoming-room-types-'));
  const vite = await createServer({ root, envFile: false, base: '/', cacheDir,
    define: {'import.meta.env.VITE_API_URL': JSON.stringify('/api')},
    server: {host: '127.0.0.1', port: 0, hmr: false, ws: false} });
  t.after(async () => { await vite.close(); await rm(cacheDir, {recursive: true, force: true}); });
  await vite.listen();
  const browser = await chromium.launch({headless: true, executablePath: '/usr/bin/chromium'});
  t.after(() => browser.close());
  const page = await browser.newPage();
  page.setDefaultTimeout(10000);
  const origin = `http://127.0.0.1:${(vite.httpServer!.address() as AddressInfo).port}`;

  const requests: string[] = [];
  let size = 25;
  const person = {id: '1', firstname: 'Test', lastname: 'Person', nationCode: 'FIN', gender: 'M',
    function: 'Athlete', accommodationRequirement: 'UNRESOLVED', roomType: 'Double shared',
    arrivalDate: '2027-03-03', departureDate: '2027-03-09', competitions: [], internalNote: ''};
  const session = {id: '2', nation: 'AUT', status: 'DRAFT', errors: 1, warnings: 2, version: 1,
    pendingDecisions: 1, documentedOpenQuestions: 1, importedAt: null, uploadedAt: '2026-11-15T12:00:00Z'};
  await page.route('**/api/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.slice(4);
    requests.push(path + url.search);
    if (path === '/athletes/1' && request.method() === 'PATCH') Object.assign(person, request.postDataJSON());
    const bodies: Record<string, unknown> = {
      '/auth/me': {username: 'tester', groups: ['incoming-admin'], permissions: ['*']},
      '/active-event-context': {events: [{id: '1', name: 'Test Event', active: true, canRead: true, canWrite: true}], selectedEventId: '1', switchingAllowed: false},
      '/import/sessions': url.searchParams.get('view') === 'nations' ? {sessions: [session], quotaUnavailable: null,
        nations: {FIN: {people: size, required: size - 1, unresolved: 1, fullyAssigned: 0,
          partiallyAssigned: 0, unassigned: size - 1, conflicts: 1, quotaContexts: 1, officialsOver: 0,
          pendingSingleRooms: 0, inapplicableApprovals: 0, approvedContexts: 0, athleteQuotaIssues: 0}}} : [session],
      '/import/sessions/2': {...session, currentVersionId:'1', approvals:[], versions:[], history:[]},
      '/athletes': [person, ...Array.from({length: size - 1}, (_, i) =>
        ({...person, id: String(i + 2), firstname: 'Fixture', lastname: String(i + 2), accommodationRequirement: 'REQUIRED'}))],
      '/athletes/1': person, '/room-bookings/grouped': [], '/fis/official-quotas': [],
    };
    await route.fulfill({status: path in bodies ? 200 : 404, json: bodies[path] ?? {}});
  });

  for (const n of [25, 100, 300]) {
    size = n;
    requests.length = 0;
    await page.setViewportSize({width: n === 300 ? 390 : 1280, height: 844});
    await page.goto(`${origin}/import`);
    const fin = page.getByRole('link', {name:'FIN', exact:true});
    await fin.waitFor();
    assert.match(await fin.locator('..').innerText(), new RegExp(n + ' Personen'));
    assert.equal(await page.getByText('Keine Importsession', {exact:true}).count(), 1);
    assert.deepEqual(requests.filter(path=>path.startsWith('/import') || path.startsWith('/athletes')),
      ['/import/sessions?view=nations']);
    await page.getByRole('textbox',{name:'Nation suchen'}).fill('fin');
    assert.equal(await page.getByRole('link',{name:'AUT', exact:true}).count(),0);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    if (n === 25) {
      await page.getByRole('link',{name:'24 Nicht disponiert', exact:true}).click();
      await page.locator('tbody tr').nth(23).waitFor();
      assert.equal(await page.locator('tbody tr').count(),24);
    }
    if (n !== 300) continue;

    await page.getByRole('link',{name:'1 Unterkunft offen', exact:true}).click();
    const row = page.getByRole('row').filter({hasText:'Test Person'});
    await row.waitFor();
    assert.equal(await page.locator('tbody tr').count(),1);
    await row.click();
    const dialog = page.getByRole('dialog',{name:'Test Person'});
    await dialog.getByRole('textbox',{name:'Bemerkung Intern'}).fill('Geprüft');
    await dialog.getByRole('button',{name:'Speichern', exact:true}).click();
    await dialog.waitFor({state:'hidden'});
    await row.click();
    assert.equal(await dialog.getByRole('textbox',{name:'Bemerkung Intern'}).inputValue(), 'Geprüft');
    await page.keyboard.press('Escape');
    assert.equal(person.internalNote,'Geprüft');
    await page.goBack();
    await fin.waitFor();
    assert.equal(requests.filter(path=>path === '/import/sessions?view=nations').length,2);
    await page.getByRole('link',{name:'1 offene Entscheidungen',exact:true}).click();
    await page.locator('#nation-workspace h2').filter({hasText:'AUT'}).waitFor();
    assert.equal(new URL(page.url()).searchParams.get('area'),'Aufgaben');
  }
});
