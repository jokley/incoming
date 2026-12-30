import assert from 'node:assert/strict';
import {test,after,before} from 'node:test';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {createServer,type ViteDevServer} from 'vite';
import {fileURLToPath} from 'node:url';
let server:ViteDevServer;let Preview:any;let Sources:React.ElementType;let rows:any;let nationReviewSelection:any;let PrimaryAction:any;let Queue:any;
before(async()=>{
  server=await createServer({configFile:false,cacheDir:fileURLToPath(new URL('../../../../node_modules/.vite-quota-preview',import.meta.url)),root:fileURLToPath(new URL('../../..',import.meta.url)),optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,hmr:false,ws:false,watch:null},esbuild:{jsx:'automatic'}});
  Sources=(await server.ssrLoadModule('/src/app/components/FisAccommodationRequests.tsx')).FisAccommodationRequests;
  const mod=await server.ssrLoadModule('/src/app/components/DataImport.tsx');Preview=mod.PreviewCard;rows=mod.athleteQuotaRows;nationReviewSelection=mod.nationReviewSelection;PrimaryAction=mod.SessionPrimaryAction;Queue=(await server.ssrLoadModule('/src/app/components/ImportQueue.tsx')).ImportQueue;
});
after(async()=>{await server?.close()});
test('the import route and quota dialog have distinct component exports', async () => {
  const importPage = await server.ssrLoadModule('/src/app/components/DataImport.tsx');
  const quota = await server.ssrLoadModule('/src/app/components/QuotaOverviewDialog.tsx');
  assert.equal(typeof importPage.DataImport, 'function');
  assert.equal(typeof quota.QuotaOverviewDialog, 'function');
  assert.equal(typeof quota.QuotaOverviewContent, 'function');
  assert.equal(typeof quota.AthleteQuotaPreviewStatus, 'function');
  assert.equal(quota.DataImport, undefined);
});

const check={topLevelDiscipline:'Snowboard',athleteQuotaUsed:40,athleteQuotaLimit:36,athleteGenderUsed:{M:21,F:19},athleteGenderLimit:20,athleteQuotaStatus:'EXCEEDED',decisionStatus:'PENDING',approvedExtent:{total:2,M:1,F:0},uncoveredExtent:{total:2,M:0,F:0}};
const preview={people:[],rooms:[],errors:[],warnings:[],quotaChecks:[],athleteQuotaChecks:[check],dispositionAnalysis:{changes:[]}};
test('four responsive preview tiles show actual family data and open decisions',()=>{
  const html=renderToStaticMarkup(createElement(Preview,{preview,peopleRows:[],roomRows:[],onOpen:()=>{}}));
  for(const label of ['Personen','Zimmerzuordnungen','Officials &amp; EZ','Athletenquote &amp; Wettbewerbsstarts','40 / 36','Familienquote','Genehmigung erforderlich'])assert.ok(html.includes(label),label);
  assert.match(html,/sm:grid-cols-2 2xl:grid-cols-4/);
  assert.deepEqual(rows(preview)[0],['Snowboard','40 / 36','21 / 20','19 / 20','Gesamtgrenze: 2 · Männer: 1 · Frauen: 0','Gesamtgrenze: 2 · Männer: 0 · Frauen: 0','Offen']);
});
test('an incomplete check is not presented as quota compliant',()=>{
  const html=renderToStaticMarkup(createElement(Preview,{preview:{...preview,athleteQuotaChecks:[{...check,athleteQuotaStatus:'INCOMPLETE'}]},peopleRows:[],roomRows:[],onOpen:()=>{}}));
  assert.match(html,/Unvollständige Quotendaten/);
});

test('a covered excess stays visibly distinct from a base-quota result',()=>{
  const html=renderToStaticMarkup(createElement(Preview,{preview:{...preview,athleteQuotaChecks:[{...check,decisionStatus:'APPROVED'}]},peopleRows:[],roomRows:[],onOpen:()=>{}}));
  assert.match(html,/Überschreitung genehmigt/);
});
test('an unresolved family cannot appear quota compliant when no rows were calculated',()=>{
  const html=renderToStaticMarkup(createElement(Preview,{preview:{...preview,athleteQuotaChecks:[],errors:[{code:'ATHLETE_QUOTA_FAMILY_UNKNOWN'}]},peopleRows:[],roomRows:[],onOpen:()=>{}}));
  assert.match(html,/Quotendaten unvollständig/);
});


test('unmapped blocking file errors remain visible in the relevant tile',()=>{
 const html=renderToStaticMarkup(createElement(Preview,{preview:{...preview,errors:[{code:'ENTRY_MISSING_COLUMNS',message:'Pflichtspalten fehlen'}]},peopleRows:[],roomRows:[],onOpen:()=>{}}));
 assert.match(html,/1 Blockierende Importfehler/);
});

test('family tile surfaces CAN one and GER two unresolved positions without summing athletes',()=>{
 const competition=(id:string,name:string,count:number)=>({id,name,gender:'M',sportEntries:[{nation:'CAN',unverifiedAdditional:count}]});
 const control={competitions:[competition('ss',"Men's Slopestyle",0),competition('ba',"Men's Big Air",1)],people:[],issues:[]};
 const data={...preview,athleteQuotaChecks:[{...check,athleteQuotaUsed:14,athleteQuotaStatus:'WITHIN_QUOTA',decisionStatus:null}],quotaOverview:{event:{rulesFixed:true},nations:[]}};
 const render=()=>renderToStaticMarkup(createElement(Preview,{preview:data,control,peopleRows:[],roomRows:[],onOpen:()=>{}}));
 const can=render();assert.ok(can.includes('14 / 36')&&can.includes('Familienquote OK')&&can.includes('1 Sportliche Prüfung offen')&&can.includes('Big Air Männer'));
 control.competitions[0].sportEntries[0].unverifiedAdditional=5;control.competitions[1].sportEntries[0].unverifiedAdditional=5;
 const ger=render();assert.ok(ger.includes('2 Wettbewerbspositionen prüfen'));assert.ok(!ger.includes('10 Wettbewerbspositionen'));
});


test('partial preview labels the file roster, not the combined nation population',()=>{
 for(const [family,label,count] of [['Snowboard','Snowboard (SB)',4],['Freestyle','Freestyle / Freeski (FS)',7]] as const){
  const data={...preview,replacementScope:{kind:'SPORT_FAMILY',family},people:Array.from({length:count},()=>({firstname:'Synthetic',lastname:'Person'}))};
  const html=renderToStaticMarkup(createElement(Preview,{preview:data,peopleRows:[],roomRows:[],onOpen:()=>{}}));
  assert.ok(html.includes(`Teilmeldung · ${label}`));
  assert.ok(html.includes(`${count} Personen`));assert.ok(html.includes('aus diesen Dateien'));
 }
 const full=renderToStaticMarkup(createElement(Preview,{preview:{...preview,replacementScope:{kind:'FULL_NATION'}},peopleRows:[],roomRows:[],onOpen:()=>{}}));
 assert.ok(full.includes('Sonderaktion · vollständiger Nationsersatz'));assert.ok(!full.includes('aus diesen Dateien'));
});


test('combined nation uses the same four tiles and keeps a partial imported session operationally open',async()=>{
 const {hasOpenSubmissions}=await import('../data/importSessions.ts');
 const combined={...preview,replacementScope:{kind:'SPORT_FAMILY',families:['Snowboard','Freestyle']},submissionSources:{Snowboard:1,Freestyle:2},people:Array.from({length:11},()=>({firstname:'Synthetic',lastname:'Person'}))};
 const html=renderToStaticMarkup(createElement(Preview,{preview:combined,peopleRows:[],roomRows:[],onOpen:()=>{}}));
 assert.ok(html.includes('Erfasster Nationsentwurf')&&html.includes('11 Personen'));
 assert.ok(!html.includes('aus diesen Dateien'));
 const session={status:'IMPORTED',submissions:[{status:'IMPORTED'},{status:'PROFESSIONALLY_REVIEWED'}]};
 assert.equal(hasOpenSubmissions(session),true);
 session.submissions[1].status='IMPORTED';assert.equal(hasOpenSubmissions(session),false);
});

const sourceSession={id:'nation',status:'PROFESSIONALLY_REVIEWED',approvals:[],submissions:[{family:'Snowboard',versionId:'1'},{family:'Freestyle',versionId:'2'}]};
test('upload and explicit review can collect all current sources',()=>{
 assert.deepEqual(nationReviewSelection({...sourceSession,preview:{submissionSources:{Freestyle:2}}}),{sourceVersionIds:['1','2']});
 assert.deepEqual(nationReviewSelection({...sourceSession,submissions:[{family:'Snowboard',versionId:'1'}]}),{sourceVersionIds:['1']});
});
test('opening a current joint review preserves approved and imported versions',()=>{
 for(const status of ['APPROVED','IMPORTED','PROFESSIONALLY_REVIEWED'])assert.equal(nationReviewSelection({...sourceSession,status,preview:{submissionSources:{Snowboard:1,Freestyle:2}}}),undefined);
});
test('corrections, stale reviews and explicit rechecks use current source ids',()=>{
 const current={...sourceSession,preview:{submissionSources:{Snowboard:1,Freestyle:2}}};
 assert.deepEqual(nationReviewSelection({...current,submissions:[{family:'Snowboard',versionId:'3'},{family:'Freestyle',versionId:'2',errors:1}]}),{sourceVersionIds:['3','2']});
 for(const flag of ['planStale','quotaRulesChanged'])assert.deepEqual(nationReviewSelection({...current,preview:{...current.preview,[flag]:true}}),{sourceVersionIds:['1','2']});
 assert.deepEqual(nationReviewSelection(current,true),{sourceVersionIds:['1','2']});
});
test('legacy reviews and deliberate full replacement retain their scope',()=>{
 assert.equal(nationReviewSelection({...sourceSession,submissions:[]}),undefined);
 assert.equal(nationReviewSelection({...sourceSession,preview:{replacementScope:{kind:'FULL_NATION'}}}),undefined);
});
const importPlan = {digest:'current', people:{create:[{name:'Neu'}], update:Array.from({length:135},(_, index)=>({personId:index + 1})), unchanged:[], remove:[]},
 memberships:{remove:Array.from({length:4},(_, index)=>({personId:index + 1, competitionId:7}))}, operations:{bookingIds:[]}};

test('CAN-style takeover shows four removals and no booking warning or checkbox', async () => {
 const {ImportTakeoverSummary} = await server.ssrLoadModule('/src/app/components/DataImport.tsx');
 const summary = renderToStaticMarkup(createElement(ImportTakeoverSummary,{plan:importPlan,hasOpenDecisions:true}));
 assert.match(summary,/1 neu · 135 aktualisiert/);
 assert.match(summary,/4 Competition-Zuordnungen werden entfernt/);
 assert.doesNotMatch(summary,/Buchung|checkbox/);
 const protectedSummary = renderToStaticMarkup(createElement(ImportTakeoverSummary,{plan:{...importPlan,
   people:{...importPlan.people,withheld:[{personId:7,name:'Geschützt',reason:'Bestehende Buchung bleibt erhalten.'}]}},hasOpenDecisions:false}));
 assert.match(protectedSummary,/1 Datensätze werden zurückgestellt/);
 assert.match(protectedSummary,/Geschützt/);
});

test('shared accommodation conflict requires joint review even with current sources', () => {
  const html = renderToStaticMarkup(createElement(PrimaryAction, {
    session: {...sourceSession, status:'DRAFT'}, files:[], loading:false, confirming:false,
    preview: {...preview, isValid:false, errors:[{code:'IMPORT_SHARED_ACCOMMODATION_CONFLICT'}],
      submissionSources:{Snowboard:1, Freestyle:2}, changePlan:importPlan},
    onPreview:()=>{}, onRecheck:()=>{}, onOpenTask:()=>{}, onImport:()=>{},
  }));
  assert.match(html, /Gemeinsame Prüfung fortsetzen/);
  assert.doesNotMatch(html, /Importieren|Übernahme prüfen/);
});

test('blocked drafts offer recheck; stale approval never offers import',()=>{
 const cases=[
  {files:[{},{}],label:'Dateien prüfen',status:'APPROVED'},
  {stale:true,label:'Prüfung fortsetzen',status:'APPROVED'},
  {missing:true,label:'Prüfung fortsetzen',status:'APPROVED'},
  {quotaChanged:true,label:'Prüfung fortsetzen',status:'APPROVED'},
  {label:'Importieren (136 Personen)',status:'PROFESSIONALLY_REVIEWED'},
  {label:'Importieren (136 Personen)',status:'APPROVED'},
  {label:'Gemeinsame Prüfung fortsetzen',status:'IMPORTED',joint:true},
  {label:'Gemeinsame Prüfung fortsetzen',status:'APPROVED',joint:true},
  {label:'Gemeinsame Prüfung fortsetzen',status:'DRAFT',joint:true,sharedConflict:true},
  {label:null,status:'IMPORTED',completed:true},
  {label:'Importieren (136 Personen)',status:'DRAFT',invalid:true,currentJoint:true},
  {label:'Entscheidungen bearbeiten',status:'WAITING_FOR_NATION',pending:true},
 ];
 for(const item of cases){
  const props={session:{...sourceSession,status:item.status,submissions:item.completed?[]:(item.joint||item.currentJoint)?sourceSession.submissions:[{status:'DRAFT'}],approvals:item.pending?[{decision:'PENDING',description:'EZ prüfen',type:'QUOTA_SINGLE_ROOMS_EXCEEDED',quotaDetails:{}}]:[]},preview:item.missing?null:{...preview,isValid:!(item.invalid||item.sharedConflict),errors:item.sharedConflict?[{code:'IMPORT_SHARED_ACCOMMODATION_CONFLICT'}]:item.invalid?[{code:'ENTRY_INVALID_ARRIVAL_DATE'}]:[],submissionSources:(item.sharedConflict||item.currentJoint)?{Snowboard:1,Freestyle:2}:undefined,changePlan:importPlan,planStale:item.stale,quotaRulesChanged:item.quotaChanged},files:item.files??[],loading:false,confirming:false,reviewConfirmed:true,onPreview:()=>{},onRecheck:()=>{},onOpenTask:()=>{},onApprove:()=>{},onImport:()=>{}};
  const html=renderToStaticMarkup(createElement(PrimaryAction,props));
  assert.equal((html.match(/<button/g)||[]).length,item.completed?0:(item.pending||item.invalid)?2:1,item.label??'completed');if(item.label)assert.ok(html.includes(item.label),item.label);
  if(item.invalid){
   assert.match(html, /<button[^>]*disabled=""[^>]*>Importieren/);
   assert.match(html, /<button(?![^>]*disabled="")[^>]*>Prüfstand erneut prüfen/);
  }
  if(item.stale||item.missing||item.quotaChanged)assert.ok(!html.includes('Importieren'));
 }
});

test('mandatory questions guide only the relevant review; unrelated and optional questions preserve release',()=>{
 const data={...preview,isValid:true,errors:[],changePlan:importPlan};
 for(const [required,relevant,expected] of [[true,true,'Rückfrage klären'],[true,false,'Importieren'],[false,true,'Importieren']] as const){
  const session={...sourceSession,status:'PROFESSIONALLY_REVIEWED',approvals:[],submissions:[],nationClarifications:{subjects:[],items:[{id:'q',required,relevant,state:'OPEN'}]}};
  const output=renderToStaticMarkup(createElement(PrimaryAction,{session,preview:data,files:[],loading:false,confirming:false,reviewConfirmed:true,onPreview:()=>{},onRecheck:()=>{},onOpenTask:()=>{},onApprove:()=>{},onImport:()=>{}}));
  assert.ok(output.includes(expected));assert.ok(!output.includes('disabled=""'));assert.equal((output.match(/<button/g)||[]).length,required&&relevant?2:1);
  assert.ok(output.includes('Importieren (136 Personen)'));
 }
});


test('closed sessions ignore historical open submissions and never auto-recheck',async()=>{
 const {hasOpenSubmissions}=await import('../data/importSessions.ts');
 for(const status of ['ARCHIVED','CANCELLED']){
  const session={...sourceSession,status,submissions:[{status:'PROFESSIONALLY_REVIEWED'}]};
  assert.equal(hasOpenSubmissions(session),false);
  assert.equal(nationReviewSelection(session,true),undefined);
 }
});

test('queue groups the current draft with the last import and only shows actionable nations by default',()=>{
 const row={...sourceSession,uploadedAt:'2026-12-01T10:00:00Z',errors:0,warnings:0,pendingDecisions:0,hasOpenSubmissions:false};
 const sessions=[
  {...row,id:'1',nation:'AUT',status:'IMPORTED',importedAt:'2026-12-01T10:00:00Z'},
  {...row,id:'2',nation:'AUT',status:'DRAFT',hasOpenSubmissions:true},
  {...row,id:'3',nation:'JPN',status:'IMPORTED',unresolvedAccommodationCount:2},
  {...row,id:'4',nation:'CAN',status:'IMPORTED',warnings:4},
 ];
 const html=renderToStaticMarkup(createElement(Queue,{sessions,selectedId:null,onSelect:()=>{},onClose:()=>{}}));
 assert.match(html,/Nationen \(3\)/);
 assert.equal((html.match(/<strong>AUT<\/strong>/g)??[]).length,1);
 for(const text of ['Letzter Import','Teilmeldung offen','Weitere Importsessions (1)','Unterkunft im Bestand offen']) assert.ok(html.includes(text),text);
 assert.ok(!html.includes('<strong>CAN</strong>'));
 assert.equal((html.match(/title="Importsession aus Warteschlange entfernen"/g)??[]).length,2);
});

test('read-only users can inspect the import but cannot upload, recheck, release or confirm',()=>{
 for(const status of ['DRAFT','PROFESSIONALLY_REVIEWED','APPROVED','IMPORTED']){
  const session={...sourceSession,status,approvals:[]};
  const html=renderToStaticMarkup(createElement(PrimaryAction,{canWrite:false,session,preview:{...preview,isValid:true,errors:[],changePlan:importPlan},files:[],loading:false,confirming:false,reviewConfirmed:true,onPreview:()=>{},onRecheck:()=>{},onOpenTask:()=>{},onApprove:()=>{},onImport:()=>{}}));
  assert.match(html,/disabled=""/);
 }
});


test('grouping switch leaves the four canonical tile totals and primary blockers unchanged',()=>{
 const props={preview,peopleRows:[],roomRows:[],onOpen:()=>{},onGrouped:()=>{}};
 const render=(grouped:boolean)=>renderToStaticMarkup(createElement(Preview,{...props,grouped}));
 const tileText=(value:string)=>value.slice(value.indexOf('<div class="mt-4 grid'));
 assert.equal(tileText(render(true)),tileText(render(false)));
 const session={...sourceSession,status:'DRAFT',errors:1,approvals:[]};
 const args={canWrite:true,session,preview:{...preview,isValid:false,errors:[{code:'ROOM_PERSON_NOT_FOUND',message:'Unknown partner'}]},files:[],loading:false,confirming:false,reviewConfirmed:true,onPreview:()=>{},onRecheck:()=>{},onOpenTask:()=>{},onApprove:()=>{},onImport:()=>{}};
 const blocked=renderToStaticMarkup(createElement(PrimaryAction,args));
 assert.ok(blocked.includes('Prüfung fortsetzen')&&!blocked.includes('>Freigeben<'));
});

test('confirmed matching FIS source collapses while conflict or required confirmation keeps the action', () => {
 const request={version:1,roomRows:[],family:'Freestyle',roomType:'Single',arrivalDate:'2027-03-06',departureDate:'2027-03-21'};
 const operative={accommodationRequirement:'REQUIRED',roomType:'Single',arrivalDate:request.arrivalDate,departureDate:request.departureDate};
 const render=(requests=[request],confirmationRequired=false)=>renderToStaticMarkup(createElement(Sources,{requests,operative,confirmationRequired,
   actionLabel:'Vorschlag übernehmen',onSelect:()=>{}}));
 assert.match(render(),/<summary[^>]*>FIS-Unterkunftsmeldungen/);
 assert.doesNotMatch(render(),/Vorschlag übernehmen/);
 assert.match(render([request],true),/Vorschlag übernehmen/);
 assert.match(render([request,{...request,family:'Snowboard',roomType:'No room'}]),/Vorschlag übernehmen/);
 assert.match(render([{...request,departureDate:'2027-03-20'}]),/Vorschlag übernehmen/);
 assert.deepEqual(operative,{accommodationRequirement:'REQUIRED',roomType:'Single',arrivalDate:'2027-03-06',departureDate:'2027-03-21'});
});
