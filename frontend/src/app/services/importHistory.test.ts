import assert from 'node:assert/strict';
import {test} from 'node:test';
import {groupImportHistory, importHistoryDocument, importHistoryTitle, type ImportHistoryEvent} from './importHistory.ts';

const event = (id: string, type = 'RECHECKED'): ImportHistoryEvent => ({id, type, title: 'Originaltitel', timestamp: '2026-12-01T10:00:00Z', user: 'Tester'});
test('consecutive checks group without hiding intervening decisions, order or individual evidence', () => {
  const history = [event('1'), event('2'), event('3', 'ACCOMMODATION_REQUIREMENT_MANUAL'), event('4'), event('5')];
  const original = JSON.stringify(history);
  assert.deepEqual(groupImportHistory(history).map(group => group.map(e => e.id)), [['5','4'],['3'],['2','1']]);
  assert.equal(JSON.stringify(history), original);
  assert.equal(groupImportHistory([event('1'), {...event('2'), decisionId: 'decision'}]).length, 2);
});
test('compact titles resolve people and import counts without leaking raw JSON', () => {
  const person = {...event('1','ACCOMMODATION_REQUIREMENT_MANUAL'), description: JSON.stringify({personKey:'p',old:{value:1},new:{value:2}})};
  assert.equal(importHistoryTitle(person, new Map([['p','Sample Official']])), 'Originaltitel · Sample Official');
  assert.equal(importHistoryTitle({...event('2','IMPORTED'),description:'{"summary":{"peopleCreated":44}}'},new Map()),'Import durchgeführt · 44 Personen angelegt');
  assert.equal(importHistoryTitle(event('3'),new Map()),'Meldung erneut geprüft');
  assert.deepEqual(importHistoryDocument(person.description)?.old,{value:1});
  for (const description of [undefined, 'Human note', '{broken', 'null', '[]']) assert.equal(importHistoryDocument(description),null);
  assert.equal(importHistoryTitle({...person,description:'{broken'},new Map()),'Originaltitel');
});
