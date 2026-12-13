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
  const preview = {eventId:'1', isValid:true, people:[], rooms:[], errors:[], warnings:[],
    quotaChecks:[], dispositionAnalysis:{changes:[], categories:{removedAthletes:{records:[]},dispositionAffected:{records:[]}}}};
  const session = {id: '2', nation: 'AUT', status: 'DRAFT', errors: 1, warnings: 2, version: 1,
    pendingDecisions: 1, documentedOpenQuestions: 1, importedAt: null, uploadedAt: '2026-11-15T12:00:00Z'};
  const detail = {...session, currentVersionId:'1', approvals:[], versions:[], history:[], preview};
  const decision = {id:'7', nation:'AUT', description:'Historische EZ-Entscheidung', decision:'APPROVED',
    importSession:{id:'2', nation:'AUT'}, people:[]};
  const eventCalls = () => requests.filter(path => path.startsWith('/import') || path.startsWith('/athletes'));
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
        nations: {AUT:{people:0, inapplicableApprovals:1, approvalReviewId:'7'}, FIN: {people: size, required: size - 1, unresolved: 1, fullyAssigned: 0,
          partiallyAssigned: 0, unassigned: size - 1, conflicts: 1, quotaContexts: 1, officialsOver: 0,
          pendingSingleRooms: 0, inapplicableApprovals: 0, approvedContexts: 0, athleteQuotaIssues: 0}}} : [{...session, matchesDecision:true}],
      '/import/sessions/2': detail,
      '/import/approvals/7': decision,
      '/import/fis/preview': {...preview, session:detail, reusedKnownFiles:true, knownFiles:true},
      '/athletes': [person, ...Array.from({length: size - 1}, (_, i) =>
        ({...person, id: String(i + 2), firstname: 'Fixture', lastname: String(i + 2), accommodationRequirement: 'REQUIRED'}))],
      '/athletes/1': person, '/room-bookings/grouped': [], '/fis/official-quotas': [],
    };
    await route.fulfill({status: path in bodies ? 200 : 404, json: bodies[path] ?? {}});
  });

  const nationList = page.getByRole('navigation', {name:'Nationenauswahl'});
  const tabs = page.getByRole('navigation', {name:'Nationsregister'});
  const fin = nationList.getByRole('link',{name:/^FIN/});
  const aut = nationList.getByRole('link',{name:/^AUT/});
  const assertActive = async (nation: typeof fin, tab: string) => {
    await nation.and(page.locator('[aria-current=true]')).waitFor();
    await tabs.getByRole('link',{name:tab, exact:true}).and(page.locator('[aria-current=page]')).waitFor();
  };

  for (const n of [25, 100, 300]) {
    size = n;
    requests.length = 0;
    await page.setViewportSize({width: n === 300 ? 390 : 1440, height: 844});
    await page.goto(`${origin}/import`);
    await fin.waitFor();
    assert.match(await fin.innerText(), new RegExp(n + ' Personen'));
    assert.equal(await aut.getAttribute('aria-current'),'true');
    assert.deepEqual(eventCalls(), ['/import/sessions?view=nations']);
    await page.getByRole('textbox',{name:'Nation suchen'}).fill('fin');
    await aut.waitFor({state:'hidden'});
    await fin.click();
    await assertActive(fin, 'Übersicht');
    await page.getByText('Keine Importsession',{exact:true}).waitFor();
    await page.getByRole('combobox',{name:'Nationen filtern'}).selectOption('Offene Aufgaben');
    await fin.waitFor();
    await page.getByRole('textbox',{name:'Nation suchen'}).clear();
    await aut.waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    assert.deepEqual(eventCalls(), ['/import/sessions?view=nations']);
    if (n === 25) {
      await page.getByRole('link',{name:'24 Nicht disponiert', exact:true}).click();
      await page.locator('tbody tr').nth(23).waitFor();
      assert.equal(await page.locator('tbody tr').count(),24);
      await assertActive(fin, 'Personen');
      await aut.click();
      await page.getByText('0 von 0 Personen').waitFor();
      await assertActive(aut, 'Personen');
      assert.equal(eventCalls().filter(path=>path === '/athletes').length,1);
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
    assert.equal(person.internalNote,'Geprüft');
    await tabs.getByRole('link',{name:'Übersicht'}).click();
    await assertActive(fin, 'Übersicht');
    await tabs.getByRole('link',{name:'Personen',exact:true}).click();
    await page.locator('tbody tr').nth(299).waitFor();
    assert.equal(await page.locator('tbody tr').count(),300);
    const requestCount = eventCalls().length;
    await page.getByRole('textbox',{name:'Athleten suchen'}).fill('Test Person');
    await page.locator('tbody tr').nth(1).waitFor({state:'hidden'});
    assert.equal(await page.locator('tbody tr').count(),1);
    assert.equal(eventCalls().length,requestCount);
    await tabs.getByRole('link',{name:'Import',exact:true}).click();
    await page.getByRole('heading',{name:'Nationsmeldung prüfen'}).waitFor();
    await assertActive(fin, 'Import');
    await aut.click();
    await page.getByRole('combobox',{name:'Importsession',exact:true}).waitFor();
    await page.getByText('FIS-Dateien hinzufügen',{exact:true}).waitFor();
    await assertActive(aut, 'Import');
    await page.locator('#fis-files-input').setInputFiles([
      {name:'AUT Entries.xlsx', mimeType:'application/octet-stream', buffer:Buffer.from('fixture')},
      {name:'AUT Room List.xlsx', mimeType:'application/octet-stream', buffer:Buffer.from('fixture')},
    ]);
    await page.getByRole('button',{name:'Dateien prüfen',exact:true}).click();
    await page.getByText('Bekannte Dateien erneut geprüft.',{exact:true}).waitFor();
    await page.getByRole('button',{name:'Importsession schließen',exact:true}).click();
    const archive = page.getByRole('dialog',{name:'Importsession schließen?'});
    await archive.getByRole('button',{name:'Abbrechen',exact:true}).click();
    await archive.waitFor({state:'hidden'});
    await tabs.getByRole('link',{name:'Übersicht'}).click();
    await page.getByRole('link',{name:'1 offene Entscheidungen',exact:true}).click();
    await page.getByRole('navigation',{name:'Importbereiche'}).getByRole('button',{name:'Klärungen',exact:true}).waitFor();
    assert.equal(new URL(page.url()).searchParams.get('area'),'Aufgaben');
    await tabs.getByRole('link',{name:'Übersicht'}).click();
    await page.getByRole('link',{name:/1 Personen mit nicht anwendbarer/}).click();
    await page.getByText('Historische EZ-Entscheidung',{exact:true}).waitFor();
    await page.getByRole('button',{name:'Importsession öffnen',exact:true}).click();
    await assertActive(aut, 'Import');

    await page.goto(`${origin}/import?nation=FIN&tab=people&athleteId=1`);
    await dialog.getByRole('textbox',{name:'Bemerkung Intern'}).waitFor();
    assert.equal(await dialog.getByRole('textbox',{name:'Bemerkung Intern'}).inputValue(), 'Geprüft');
  }
});
