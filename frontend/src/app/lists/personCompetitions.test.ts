import assert from 'node:assert/strict';
import test from 'node:test';
import {createListRows, groupListRows, filterListRows, type ListFilters} from './listEngine.ts';
import {defaultPersonExportKeys, exportExcel, personExportColumns} from './listExports.ts';
import type {Athlete, RoomBooking} from '../types.ts';

test('person list preserves original disciplines alongside their compact label',()=>{
 const person={id:'1',firstname:'Synthetic',lastname:'Person',nationCode:'ITA',single_room_status:'NONE',quotaDisciplines:['Freestyle'],
  discipline:'Legacy',disciplines:["Men's Moguls","Men's Dual Moguls"],competitions:[{name:"Men's Moguls"},{name:"Men's Dual Moguls"},{name:"Men's Moguls"}]} as Athlete;
 const [row,official]=createListRows([person,{...person,id:'2',function:'NSA Coach',disciplines:[],competitions:[]}],[]);
 assert.equal(row.eventGroups,'Freestyle');assert.equal(row.competitionNames,"Men's Moguls · Men's Dual Moguls");
 assert.equal(row.competitionLabel,'Moguls');assert.equal(row.compactDiscipline,'Moguls');assert.deepEqual(row.competitionBases,['Moguls','Dual Moguls']);
 assert.equal(row.discipline,'Moguls • Dual Moguls');
 assert.equal(official.eventGroups,'Freestyle');assert.equal(official.competitionNames,'');
});

const guest={id:'guest',firstname:'One',lastname:'Guest',nationCode:'AUT',accommodationCoverage:{coverageStatus:'FULLY_ASSIGNED',segments:[],openIntervals:[],conflicts:[]}} as unknown as Athlete;
const booking=(id:string,hotel:string,start:string,single:boolean):RoomBooking=>({id,hotel:{id:hotel,name:hotel,accommodationType:hotel==='Extern'?'EXTERNAL':'STANDARD'},roomType:hotel==='Extern'?null:{id:'dz',name:'DZ',maxPersons:2},roomNumber:id,checkInDate:start,checkOutDate:'2027-03-20',countsAsSingle:single,occupants:[{athlete:guest}]} as unknown as RoomBooking);
test('person rows retain ordered segments, independent single-use flags and person coverage',()=>{
 const [row]=createListRows([guest],[booking('b','Hotel B','2027-03-15',false),booking('a','Hotel A','2027-03-10',true)]);
 assert.equal(row.id,guest.id);assert.equal(row.accommodationStatus,'Zugewiesen');
 assert.deepEqual(row.segments.map(s=>[s.bookingId,s.hotel,s.arrival,s.departure,s.roomType,s.countsAsSingle]),[
  ['a','Hotel A','2027-03-10','2027-03-20','DZ',true],['b','Hotel B','2027-03-15','2027-03-20','DZ',false],
 ]);
 assert.equal(createListRows([guest],[]).length,1);
 assert.deepEqual(createListRows([{...guest,accommodationRequirement:'NO_ROOM'}],[])[0].segments,[]);
 const external=createListRows([guest],[booking('e','Extern','2027-03-10',false)])[0];
 assert.equal(external.segments[0].room,'Extern');assert.equal(external.segments[0].roomType,'Extern');
});

test('operative room wishes are independent of external and internal bookings', () => {
 const people = [
  {...guest, id:'1', roomType:'Single'}, {...guest, id:'2', roomType:'Double shared'},
  {...guest, id:'3', roomType:'Single'}, {...guest, id:'4', roomType:null},
 ];
 const bookings = people.map((athlete, index) => {
  const isExternal = index < 2;
  const room = booking(athlete.id, isExternal ? 'Extern' : 'Hotel A', '2027-03-10', false);
  return {...room, hotel:{...room.hotel, name:isExternal ? 'Kühtai Halfpipe' : room.hotel.name},
   occupants:[{id:room.id,roomBookingId:room.id,athlete}]};
 });
 assert.deepEqual(createListRows(people, bookings).map(row => [row.roomType, row.roomWish]), [
  ['Extern','EZ'], ['Extern','DZ'], ['DZ','EZ'], ['DZ','—'],
 ]);
});

test('No Dispo combines with Halfpipe, role and nation without matching No Room or unassigned people', () => {
 const reserve = {...guest,id:'reserve',function:'Athlete',accommodationRequirement:'NO_DISPO',
  competitions:[{id:'hp',name:"Men's Snowboard Halfpipe"}]} as Athlete;
 const people: Athlete[] = [reserve, {...reserve,id:'coach',function:'NSA Coach'},
  {...reserve,id:'no-room',accommodationRequirement:'NO_ROOM'},
  {...reserve,id:'unassigned',accommodationRequirement:'REQUIRED'},
  {...reserve,id:'other-nation',nationCode:'GER'},
  {...reserve,id:'other-competition',competitions:[]}];
 const filters: ListFilters = {search:'',athleteRemark:'',internalNote:'',selection:'',discipline:['Halfpipe'],
  nation:['AUT'],role:['Athlete'],hotel:'',status:'',hint:['no-dispo'],movement:'',period:'',assignedOnly:false};
 assert.deepEqual(filterListRows(createListRows(people, []),'none',filters).map(row => row.id), ['reserve']);
});
test('hotel groups project the correct bookings and count distinct people',()=>{
 const rows=createListRows([guest],[booking('b','Hotel B','2027-03-15',false),booking('a','Hotel A','2027-03-10',true),booking('c','Hotel A','2027-03-17',false)]);
 const groups=groupListRows(rows,'hotels');
 assert.deepEqual(groups.map(g=>[g.label,g.count,g.rows.map(r=>r.bookingId)]),[['Hotel A',1,['a','c']],['Hotel B',1,['b']]]);
 assert.deepEqual(groups.flatMap(g=>g.rows).map(r=>r.segments.length),[1,1,1]);
 assert.equal(groupListRows(rows,'nations')[0].rows.length,1);
});

test('segment order is independent of API order, including date and hotel ties',()=>{
 const input=[booking('z','Hotel B','2027-03-10',false),booking('b','Hotel A','2027-03-10',true),booking('a','Hotel A','2027-03-10',false)];
 const before=JSON.stringify(input);
 assert.deepEqual(createListRows([guest],input)[0].segments.map(s=>s.bookingId),['a','b','z']);
 assert.equal(JSON.stringify(input),before);
 assert.deepEqual(createListRows([guest],[...input].reverse())[0].segments,createListRows([guest],input)[0].segments);
});

test('hotel filters scope stays while general text searches retain the person timeline',()=>{
 const rows=createListRows([guest],[booking('a','Hotel A','2027-03-10',false),booking('b','Hotel B','2027-03-15',true)]);
 const filters:ListFilters={search:'',athleteRemark:'',internalNote:'',selection:'',discipline:'',nation:'',role:'',hotel:'Hotel B',status:'',hint:'',movement:'',period:'',assignedOnly:false};
 assert.equal(filterListRows(rows,'none',filters)[0].segments.length,1);
 assert.deepEqual(filterListRows(rows,'hotels',filters).map(row=>row.bookingId),['b']);
 assert.equal(filterListRows(rows,'none',{...filters,hotel:'',search:'Hotel B'})[0].segments.length,2);
 assert.equal(filterListRows(rows,'none',{...filters,hotel:'',hint:'single-room'}).length,1);
 const today=new Date().toISOString().slice(0,10);
 const current=createListRows([guest],[booking('a','Hotel A','2020-01-01',false),booking('b','Hotel B',today,true)]);
 assert.equal(filterListRows(current,'none',{...filters,hotel:'',movement:'arrival',period:'today'})[0].segments.length,2);
 assert.deepEqual(filterListRows(current,'hotels',{...filters,hotel:'',movement:'arrival',period:'today'}).map(row=>row.bookingId),['b']);
});

test('Excel keeps hotel, room and dates together and includes the room wish only when selected',async()=>{
 const rows=createListRows([{...guest,roomType:'Single',accommodationRequirement:'NO_DISPO',hasFisAccommodationDeviation:true,fisAccommodationDeviationReasons:['Zimmertyp','Zimmerpartner']}],[booking('b','Hotel B','2027-03-15',false),booking('a','Hotel A','2027-03-10',true)]);
 const originalDocument=Object.getOwnPropertyDescriptor(globalThis,'document');
 const originalCreate=URL.createObjectURL;
 const originalTimeout=globalThis.setTimeout;
 let blob:Blob|undefined;
 try {
  Object.defineProperty(globalThis,'document',{configurable:true,value:{createElement:()=>({click(){}})}});
  URL.createObjectURL=(value)=>{blob=value as Blob;return 'blob:test';};
  globalThis.setTimeout=(()=>0) as unknown as typeof setTimeout;
  exportExcel(rows,'nations');
  const personXml=await blob!.text();
  const deviation = 'Zimmertyp, Zimmerpartner';
  assert.match(personXml,/Abweichung FIS/);
  assert.doesNotMatch(personXml,/>Zimmerwunsch</);
  assert.equal(personXml.split(deviation).length-1, 2);
  assert.doesNotMatch(personXml,/Hotel A\nHotel B/);
  const stays = [...personXml.matchAll(/<row r="[23]">.*?<\/row>/gs)].map(match=>match[0]);
  assert.match(stays[0], /Hotel A.*DZ01.*10\.03\.2027.*20\.03\.2027.*>Ja</);
  assert.match(stays[1], /Hotel B.*DZ01.*15\.03\.2027.*20\.03\.2027.*>Nein</);
  exportExcel(rows, 'nations', ['hotel', 'arrival']);
  const selected = await blob!.text();
  assert.match(selected, />Hotel<.*>Anreise</);
  assert.doesNotMatch(selected, />Zimmer<|>Abreise<|>Abweichung FIS</);
  const header = (xml: string) => [...(xml.match(/<row r="1">.*?<\/row>/s)?.[0] ?? '').matchAll(/<t[^>]*>(.*?)<\/t>/g)].map(match=>match[1]);
  assert.ok(!defaultPersonExportKeys.includes('roomWish'));
  exportExcel(rows, 'nations', defaultPersonExportKeys);
  assert.deepEqual(header(await blob!.text()), personExportColumns.filter(([key])=>defaultPersonExportKeys.includes(key)).map(([,label])=>label));
  const noDispo = filterListRows(rows, 'none', {search:'',athleteRemark:'',internalNote:'',selection:'',discipline:'',
   nation:'',role:'',hotel:'',status:'',hint:['no-dispo'],movement:'',period:'',assignedOnly:false});
  exportExcel(noDispo, 'nations', ['roomType', 'roomWish', 'name']);
  const withWish = await blob!.text();
  assert.deepEqual(header(withWish), ['Zimmerart','Zimmerwunsch','Name']);
  assert.equal((withWish.match(/>DZ<.*?>EZ<.*?>Guest, One</g) ?? []).length, 2);
  exportExcel(rows,'hotels');
  const hotelXml=await blob!.text();
  assert.equal((hotelXml.match(/<row r=/g)||[]).length,3);
  assert.equal(hotelXml.split(deviation).length-1, 2);
  assert.match(hotelXml,/Hotel A/);assert.match(hotelXml,/Hotel B/);
 } finally {
  if(originalDocument)Object.defineProperty(globalThis,'document',originalDocument);else Reflect.deleteProperty(globalThis,'document');
  URL.createObjectURL=originalCreate;globalThis.setTimeout=originalTimeout;
 }
});

test('Excel contains separate special-rate and approved-extra surcharge columns with segment values',async()=>{
 const approved={...guest,gender:'M',single_room_status:'APPROVED_EXTRA',accommodationRateCategory:'SPECIAL',competitions:[{quotaDiscipline:'Ski Cross'}],approvedQuotaContexts:[{nationCode:'AUT',discipline:'Ski Cross',gender:'M'}]} as unknown as Athlete;
 const rooms=[booking('single','Hotel B','2027-03-15',true),booking('double','Hotel A','2027-03-10',false)].map(room=>({...room,occupants:[{id:room.id,roomBookingId:room.id,athlete:approved}]}));
 const quota=[{nationCode:'AUT',discipline:'Ski Cross',gender:'M',singleRoomsAllowed:0,singleRoomAllocations:[{personId:approved.id,status:'APPROVED_EXTRA',context:['AUT','Ski Cross','M']}]}] as never;
 const rows=createListRows([approved],rooms,[],quota);
 const originalDocument=Object.getOwnPropertyDescriptor(globalThis,'document');const originalCreate=URL.createObjectURL;const originalTimeout=globalThis.setTimeout;let blob:Blob|undefined;
 try{
  Object.defineProperty(globalThis,'document',{configurable:true,value:{createElement:()=>({click(){}})}});URL.createObjectURL=(value)=>{blob=value as Blob;return 'blob:test';};globalThis.setTimeout=(()=>0) as unknown as typeof setTimeout;
  exportExcel(rows,'nations');const xml=await blob!.text();
  assert.match(xml,/Sondertarif/);assert.match(xml,/Genehmigtes zusätzliches EZ/);assert.match(xml,/>Nein<.*>Ja</s);assert.match(xml,/<c r="AA1"/);
  exportExcel(rows,'hotels');const hotelXml=await blob!.text();assert.match(hotelXml,/Genehmigtes zusätzliches EZ/);assert.match(hotelXml,/Hotel A/);assert.match(hotelXml,/Hotel B/);
 }finally{if(originalDocument)Object.defineProperty(globalThis,'document',originalDocument);else Reflect.deleteProperty(globalThis,'document');URL.createObjectURL=originalCreate;globalThis.setTimeout=originalTimeout;}
});


test('room labels stay equal across adjacent bookings and unique across inventory slots', () => {
 const bookings = [
  {...booking('a','Hotel A','2027-03-04',false),roomNumber:'Kcf-7',checkOutDate:'2027-03-06'},
  {...booking('b','Hotel A','2027-03-06',false),roomNumber:'Kcf-7'},
  {...booking('c','Hotel A','2027-03-09',false),roomNumber:'Kcf-9'},
 ];
 assert.deepEqual(createListRows([guest], bookings)[0].segments.map(row=>row.room), ['DZ01','DZ01','DZ02']);
});

test('multiple choices match within each filter and combine across filters', () => {
 const rows = createListRows([guest], [booking('a','Hotel A','2027-03-10',false), booking('b','Hotel B','2027-03-15',true)]);
 const filters: ListFilters = {search:'',athleteRemark:'',internalNote:'',selection:'',discipline:'',
  nation:['AUT','GER'],role:'',hotel:['Hotel A','Hotel B'],status:'',hint:'',movement:'',period:'',assignedOnly:false};
 assert.deepEqual(filterListRows(rows,'nations',filters).map(row=>row.bookingId), ['a','b']);
 assert.deepEqual(filterListRows(rows,'nations',{...filters,hint:['single-room','import']}).map(row=>row.bookingId), ['b']);
 assert.deepEqual(filterListRows(rows,'nations',{...filters,nation:['GER','FRA']}), []);
});


test('gender, nation, hotel and sport filters combine and Excel repeats person data per booking',async()=>{
 const p = {...guest,gender:'F',nationCode:'CHN',competitions:[
   {id:'ski',name:"Women's Ski Slopestyle",sport:'Freeski'},
   {id:'cross',name:"Women's Snowboard Cross",sport:'Snowboard'},
 ]} as Athlete;
 const men = {...guest,id:'man',gender:'MALE',nationCode:'AUT'} as Athlete;
 const unknown = {...guest,id:'unknown',gender:'X'} as Athlete;
 const stays = [booking('a','Hotel A','2027-03-10',true),booking('b','Hotel B','2027-03-15',false)]
   .map(row => ({...row,occupants:[{...row.occupants[0],athlete:p}]}));
 const rows = createListRows([p,men,unknown],stays);
 assert.deepEqual(rows.map(row=>row.gender), ['W','M','–']);
 const filters: ListFilters = {search:'',athleteRemark:'',internalNote:'',selection:'',discipline:['Slopestyle'],
  sportArea:['Freestyle'],gender:['M','W'],nation:['CHN','AUT'],role:'',hotel:['Hotel A','Hotel B'],status:'',hint:'',movement:'',period:'',assignedOnly:false};
 assert.deepEqual(filterListRows(rows,'none',filters).map(row=>row.bookingId), ['a','b']);
 assert.equal(new Set(filterListRows(rows,'nations',filters).map(row=>row.id)).size,1);
 assert.deepEqual(filterListRows(rows,'none',{...filters,sportArea:['Snowboard']}), []);
 const previousDocument=Object.getOwnPropertyDescriptor(globalThis,'document'),create=URL.createObjectURL,timeout=globalThis.setTimeout;
 let blob:Blob|undefined;
 try {
  Object.defineProperty(globalThis,'document',{configurable:true,value:{createElement:()=>({click(){}})}});
  URL.createObjectURL=value=>{blob=value as Blob;return 'blob:test';};globalThis.setTimeout=(()=>0) as unknown as typeof setTimeout;
  exportExcel(rows,'none',['gender','sportArea','discipline','arrival']);
  const xml=await blob!.text();
  assert.equal((xml.match(/>Weiblich</g)||[]).length,2);
  assert.match(xml,/>Männlich</);
  assert.match(xml,/>–</);
  assert.match(xml,/Snowboard · Freestyle \/ Freeski/);
  assert.match(xml,/Slopestyle · Snowboard Cross/);
 } finally {
  if(previousDocument) Object.defineProperty(globalThis,'document',previousDocument);else Reflect.deleteProperty(globalThis,'document');
  URL.createObjectURL=create;globalThis.setTimeout=timeout;
 }
});
