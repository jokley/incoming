import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { AddressInfo } from 'node:net';
import { chromium } from 'playwright';
import { createServer } from 'vite';

test('both room selectors retain legacy values and offer only supported new room types', async t => {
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
  const athlete = {id: '1', firstname: 'Test', lastname: 'Person', nationCode: 'AUT', gender: 'M',
    function: 'Athlete', accommodationRequirement: 'REQUIRED', roomType: '', sharedWithName: '', competitions: []};
  const source = {family: 'Freestyle', version: 1, roomRows: [], roomType: 'Apartment'};
  const importPerson = {...athlete, matchKey: '1', rowNumber: 2, roomType: 'Double single',
    arrivalDate: '2027-03-09', departureDate: '2027-03-15', reportedAccommodationRequests: [source]};
  const session = {id: '1', nation: 'AUT', status: 'PROFESSIONALLY_REVIEWED', errors: 0, warnings: 0, version: 1, currentVersionId: '1',
    uploadedAt: '2026-11-15T12:00:00Z', uploadedBy: 'Test', submissions: [],
    approvals: [], versions: [], history: [], importControl: {people: [], issues: [], competitions: []},
    preview: {eventId: '1', isValid: true, dispositionAnalysis: {changes: [], categories: {removedAthletes: {records: []}, dispositionAffected: {records: []}}}, people: [importPerson], rooms: [], errors: [], warnings: [], quotaChecks: [],
      changePlan: {digest: 'test-plan', people: {create: [], update: [], unchanged: [], remove: []},
        operations: {bookings: [], bookingIds: [], deleteEmptyBookingIds: [], partnerIds: []}, memberships: {add: [], remove: []}}}};
  const patches: Array<Record<string, unknown>> = [];
  await page.route('**/api/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.slice(4);
    if (path === '/athletes/1' && request.method() === 'PATCH') {
      patches.push(request.postDataJSON());
      Object.assign(athlete, patches.at(-1));
    }
    const bodies: Record<string, unknown> = {
      '/auth/me': {username: 'tester', groups: ['incoming-admin'], permissions: ['*']},
      '/active-event-context': {events: [{id: '1', name: 'Test Event', active: true, canRead: true, canWrite: true}], selectedEventId: '1', switchingAllowed: false},
      '/athletes': [athlete], '/athletes/1': {...athlete, reportedAccommodationRequests: [source]},
      '/import/sessions': {sessions: [session], nations: {}, quotaUnavailable: null}, '/import/sessions/1': session,
      '/room-bookings/grouped': [], '/fis/official-quotas': [],
    };
    await route.fulfill({status: path in bodies ? 200 : 404, json: bodies[path] ?? {}});
  });
  const open = async (roomType: string) => {
    athlete.roomType = roomType;
    await page.goto(`${origin}/athletes?athleteId=1`);
    const dialog = page.getByRole('dialog', {name: 'Test Person'});
    await dialog.waitFor().catch(async error => { throw new Error(await page.locator('body').innerText(), {cause: error}); });
    return dialog;
  };
  for (const saved of ['Double', 'Double single', 'Apartment', 'Appartment']) {
    const dialog = await open(saved);
    const select = dialog.getByRole('combobox', {name: 'Gewünschter Zimmertyp'});
    assert.equal(await select.innerText(), saved);
    await select.click();
    const options = page.getByRole('option');
    assert.deepEqual(await options.allTextContents(), [saved, 'Einzelzimmer', 'Doppelzimmer', 'Doppelzimmer (Einzelbelegung)']);
    assert.equal(await page.getByRole('option', {name: saved, exact: true}).isDisabled(), true);
    await page.keyboard.press('Escape');
    await dialog.getByRole('button', {name: 'Speichern', exact: true}).click();
    await dialog.waitFor({state: 'hidden'});
    assert.equal(Object.hasOwn(patches.at(-1)!, 'roomType'), false);
    assert.equal(athlete.roomType, saved);
  }
  for (const [label, value] of [['Einzelzimmer', 'Single'], ['Doppelzimmer (Einzelbelegung)', 'Double alone'], ['Doppelzimmer', 'Double shared']]) {
    const dialog = await open('Double');
    await dialog.getByRole('combobox', {name: 'Gewünschter Zimmertyp'}).click();
    await page.getByRole('option', {name: label, exact: true}).click();
    assert.equal(await dialog.getByRole('combobox', {name: 'Gewünschter Zimmertyp'}).innerText(), label);
    await dialog.getByRole('button', {name: 'Speichern', exact: true}).click();
    await dialog.waitFor({state: 'hidden'});
    assert.equal(patches.at(-1)?.roomType, value);
    assert.equal(source.roomType, 'Apartment');
  }
  athlete.sharedWithName = 'Zimmer Partner';
  const sharedDialog = await open('Double shared');
  await sharedDialog.getByRole('combobox', {name: 'Gewünschter Zimmertyp'}).click();
  await page.getByRole('option', {name: 'Doppelzimmer (Einzelbelegung)', exact: true}).click();
  const save = sharedDialog.getByRole('button', {name: 'Speichern', exact: true});
  assert.equal(await save.isDisabled(), true);
  assert.equal(await sharedDialog.getByRole('textbox', {name: 'Gewünschter Zimmerpartner'}).inputValue(), 'Zimmer Partner');
  await sharedDialog.getByRole('button', {name: 'Partnerwunsch entfernen'}).click();
  await save.click();
  await sharedDialog.waitFor({state: 'hidden'});
  assert.equal(patches.at(-1)?.confirmPartnerRemoval, true);
  assert.equal(patches.at(-1)?.sharedWithName, null);

  Object.assign(athlete, {arrivalDate: '2027-03-09', departureDate: '2027-03-15'});
  const splitDialog = await open('Double shared');
  assert.equal(await splitDialog.getByLabel('Anreise', {exact: true}).inputValue(), '2027-03-09');
  assert.equal(await splitDialog.getByRole('combobox', {name: 'Gewünschter Zimmertyp'}).innerText(), 'Doppelzimmer');
  await splitDialog.getByRole('button', {name: 'Aufenthalt teilen', exact: true}).click();
  const sectionLabels = splitDialog.locator('label').filter({hasText: /^(Anreise Abschnitt|Abreise Abschnitt|Zimmertyp|Zimmerpartnerwunsch)/});
  assert.equal(await sectionLabels.count(), 8);
  assert.deepEqual(await sectionLabels.evaluateAll(labels => labels.map(label => label.getAttribute('data-shrink'))), Array(8).fill('true'));
  const sectionType = splitDialog.locator('#stay-room-type-0');
  assert.equal(await sectionType.innerText(), 'Doppelzimmer');
  await sectionType.click();
  assert.deepEqual(await page.getByRole('option').allTextContents(), ['Einzelzimmer', 'Doppelzimmer', 'Doppelzimmer (Einzelbelegung)']);
  await page.keyboard.press('Escape');

  await splitDialog.getByLabel('Anreise Abschnitt 2').fill('2027-03-11');
  assert.match(await splitDialog.innerText(), /Lücke ohne Unterkunftsbedarf/);
  const partnerFields = splitDialog.getByRole('textbox', {name: 'Zimmerpartnerwunsch'});
  await partnerFields.nth(0).fill('Partner Eins');
  await partnerFields.nth(1).fill('Partner Zwei');
  await splitDialog.getByRole('button', {name: 'Speichern', exact: true}).click();
  await splitDialog.waitFor({state: 'hidden'});
  assert.deepEqual(patches.at(-1)?.operativeStaySegments, [
    {checkInDate: '2027-03-09', checkOutDate: '2027-03-10', roomType: 'Double shared', sharedWithName: 'Partner Eins'},
    {checkInDate: '2027-03-11', checkOutDate: '2027-03-15', roomType: 'Double shared', sharedWithName: 'Partner Zwei'},
  ]);
  const reopened = await open('Double shared');
  assert.equal(await reopened.getByLabel('Anreise Abschnitt 2').inputValue(), '2027-03-11');
  assert.match(await reopened.innerText(), /Lücke ohne Unterkunftsbedarf/);
  const reloadedPartners = reopened.getByRole('textbox', {name: 'Zimmerpartnerwunsch'});
  assert.equal(await reloadedPartners.nth(0).inputValue(), 'Partner Eins');
  assert.equal(await reloadedPartners.nth(1).inputValue(), 'Partner Zwei');
  const savedLabels = reopened.locator('label').filter({hasText: /^(Anreise Abschnitt|Abreise Abschnitt|Zimmertyp|Zimmerpartnerwunsch)/});
  assert.deepEqual(await savedLabels.evaluateAll(labels => labels.map(label => label.getAttribute('data-shrink'))), Array(8).fill('true'));


  await page.goto(`${origin}/import?sessionId=1`);
  await page.getByRole('button', {name: /^Personen/}).first().click().catch(async error => { throw new Error(await page.locator('body').innerText(), {cause: error}); });
  await page.getByRole('button', {name: 'Importdetails Test Person'}).click();
  const dialog = page.getByRole('dialog', {name: 'Test Person'});
  const select = page.locator('#import-operative-room-type');
  assert.equal(await select.innerText().catch(async error => { throw new Error(await page.locator('body').innerText(), {cause: error}); }), 'Double single');
  assert.equal(await dialog.getByRole('button', {name: 'Speichern', exact: true}).isDisabled(), true);
  const label = dialog.locator('label[for="import-operative-room-type"]');
  for (const width of [1280, 390]) {
    await page.setViewportSize({width, height: 844});
    assert.equal(await label.getAttribute('data-shrink'), 'true');
    const labelBounds = await label.boundingBox();
    const valueBounds = await select.boundingBox();
    assert.ok(labelBounds && valueBounds && labelBounds.y + labelBounds.height < valueBounds.y + 12);
    await dialog.locator('dt').getByText('Zimmerpartner', {exact: true}).waitFor();
  }
  await select.click();
  assert.deepEqual(await page.getByRole('option').allTextContents(), ['Double single', 'Einzelzimmer', 'Doppelzimmer', 'Doppelzimmer (Einzelbelegung)']);
  assert.equal(await page.getByRole('option', {name: 'Double single', exact: true}).isDisabled(), true);
  await page.getByRole('option', {name: 'Doppelzimmer (Einzelbelegung)', exact: true}).click();
  assert.equal(await select.innerText(), 'Doppelzimmer (Einzelbelegung)');
  assert.equal(await dialog.getByRole('button', {name: 'Speichern', exact: true}).isEnabled(), true);
  assert.equal(importPerson.roomType, 'Double single');

});
