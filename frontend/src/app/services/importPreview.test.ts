import test from 'node:test';
import assert from 'node:assert/strict';
import { currentPreviewDetail, canApproveSingleRoomSelection, canonicalSessionState } from './importPreview.ts';
import type { ImportSession } from '../data/importSessions.ts';
import { fisUploadPairs, previewFisSelection, type FisUploadFile, type FisUploadResult } from './importPreview.ts';

const assignments: FisUploadFile[] = [
  {index:0,filename:'sb-room.xlsx',nation:'NZL',family:'Snowboard',fileType:'roomlist',metadataFromFilename:true},
  {index:1,filename:'fs-entry.xlsx',nation:'NZL',family:'Freestyle',fileType:'entries',metadataFromFilename:false},
  {index:2,filename:'sb-entry.xlsx',nation:'NZL',family:'Snowboard',fileType:'entries',metadataFromFilename:false},
  {index:3,filename:'fs-room.xlsx',nation:'NZL',family:'Freestyle',fileType:'roomlist',metadataFromFilename:true},
];
const uploads = assignments.map(item => new File(['original'],item.filename));

test('all four slots are paired by parsed content, independent of selection order', () => {
  const permute = <T,>(values:T[]):T[][] => values.length ? values.flatMap((item,i)=>permute(values.filter((_,j)=>j!==i)).map(rest=>[item,...rest])) : [[]];
  for (const order of permute(assignments)) {
    const files = order.map(item => uploads[item.index]);
    const pairs = fisUploadPairs(files, order.map((item,index)=>({...item,index})));
    assert.deepEqual(pairs.map(pair=>pair.map(file=>file.name)),[['fs-entry.xlsx','fs-room.xlsx'],['sb-entry.xlsx','sb-room.xlsx']]);
  }
});

test('single family remains supported; missing pairs, duplicates and mixed nations stop before upload', () => {
  assert.deepEqual(fisUploadPairs(uploads.slice(1,2).concat(uploads.slice(3)), [assignments[1],assignments[3]].map((item,index)=>({...item,index}))).length,1);
  assert.throws(()=>fisUploadPairs(uploads.slice(0,3),assignments.slice(0,3)),/ergänzen/);
  assert.throws(()=>fisUploadPairs(uploads,assignments.map((item,i)=>i===1?{...item,nation:'AUT'}:item)),/Nation/);
  assert.throws(()=>fisUploadPairs(uploads,[assignments[0],assignments[0],assignments[2],assignments[3]]),/einmal/);
});

test('both source uploads finish before the single common review is returned', async () => {
  const calls:string[]=[];
  const session = {id:'1',status:'DRAFT',submissions:[{family:'Freestyle',versionId:'10'},{family:'Snowboard',versionId:'11'}],preview:{replacementScope:{kind:'SPORT_FAMILY',family:'Snowboard'}}} as ImportSession;
  const result = await previewFisSelection(fisUploadPairs(uploads,assignments), async files => {
    calls.push(files[0].name);return {session} as FisUploadResult;
  },async (id,selection)=>{
    calls.push('review');assert.equal(id,'1');assert.deepEqual(selection.sourceVersionIds,['10','11']);
    return {...session,preview:{...session.preview,submissionSources:{Freestyle:10,Snowboard:11}}} as ImportSession;
  });
  assert.deepEqual(calls,['fs-entry.xlsx','sb-entry.xlsx','review']);
  assert.deepEqual(result.session?.preview?.submissionSources,{Freestyle:10,Snowboard:11});
});

test('identical upload preserves the current common review and approvals without a new revision', async () => {
  const session = {id:'1',status:'APPROVED',currentVersionId:'12',approvals:[{id:'approval'}],submissions:[{family:'Freestyle',versionId:'10'},{family:'Snowboard',versionId:'11'}],preview:{submissionSources:{Freestyle:10,Snowboard:11}}} as unknown as ImportSession;
  const result=await previewFisSelection(fisUploadPairs(uploads,assignments),async()=>({session,reusedKnownFiles:true} as FisUploadResult),async()=>{throw Error('must not recheck');});
  assert.equal(result.session,session);assert.equal(result.knownFiles,true);
});

test('failed second source never exposes a partial person review', async () => {
  let count=0;
  await assert.rejects(previewFisSelection(fisUploadPairs(uploads,assignments),async()=>{
    if (++count===2) throw Error('upload failed');
    return {session:{id:'1'}} as FisUploadResult;
  },async()=>{throw Error('must not recheck partial upload');}),/upload failed/);
});

test('open person and quota dialogs reflect crown set/remove without reopening', () => {
  const personDialog: {title:string;rows:(string | number)[][]} = { title: 'Personen der Importvorschau', rows: [['no crown', '+EZ offen']] };
  const quotaDialog: {title:string;rows:(string | number)[][]} = { title: 'Quota & EZ', rows: [[1]] };
  const canonical = { people: [['Weltmeister', 'Einzelzimmer']], rooms: [['Weltmeister']], quota: [[0]] };
  assert.deepEqual(currentPreviewDetail(personDialog, canonical)?.rows, canonical.people);
  assert.deepEqual(currentPreviewDetail(quotaDialog, canonical)?.rows, canonical.quota);
  const removed = { people: [['no crown', '+EZ offen']], rooms: [['+EZ offen']], quota: [[1]] };
  assert.deepEqual(currentPreviewDetail(personDialog, removed)?.rows, removed.people);
  assert.deepEqual(currentPreviewDetail(quotaDialog, removed)?.rows, removed.quota);
  assert.deepEqual(personDialog.rows, [['no crown', '+EZ offen']]);
});

test('one or multiple people can be approved without selecting the entire excess', () => {
  assert.equal(canApproveSingleRoomSelection(['A'], 3), true);
  assert.equal(canApproveSingleRoomSelection(['A','B'], 3), true);
  assert.equal(canApproveSingleRoomSelection(['A','B','C'], 3), true);
  assert.equal(canApproveSingleRoomSelection([], 3), false);
  assert.equal(canApproveSingleRoomSelection(['A','A'], 3), false);
  assert.equal(canApproveSingleRoomSelection(['A','B'], 1), false);
});

test('release replaces the canonical preview used by card, markers and open details', () => {
  const session = {status:'APPROVED',preview:{quotaChecks:[{singleRoomsPending:0}],people:[{singleRoomEntitlement:'APPROVED_EXTRA'}]}} as unknown as ImportSession;
  const state = canonicalSessionState(session);
  assert.equal(state.selected,session);
  assert.equal(state.preview,session.preview);
  assert.equal(state.preview?.quotaChecks?.[0].singleRoomsPending,0);
  assert.equal(state.preview?.people[0].singleRoomEntitlement,'APPROVED_EXTRA');
  const oldDialog = {title:'Quota & EZ',rows:[['+1 EZ offen']]};
  assert.deepEqual(currentPreviewDetail(oldDialog,{people:[['Mehrpreis genehmigt']],rooms:[],quota:[['✓']]})?.rows,[['✓']]);
});
