import test from 'node:test';
import assert from 'node:assert/strict';
import { accommodationSurcharge, accommodationSurchargeEvidence, accommodationSurchargeLabel } from './accommodationSurcharge.ts';
import { createListRows } from '../lists/listEngine.ts';
import { evaluateAllQuotaGroups, quotaAssignmentsFromBookings } from './quotaEvaluation.ts';
import type { OfficialQuotaUsage } from './fisRules.ts';
import type { Athlete, RoomBooking } from '../types.ts';

const person=(extra:Partial<Athlete>={})=>({id:'1',firstname:'One',lastname:'Person',nationCode:'AUS',function:'Athlete',single_room_status:'NONE',...extra} as Athlete);
const approvedPerson=(extra:Partial<Athlete>={})=>person({gender:'M',single_room_status:'APPROVED_EXTRA',competitions:[{quotaDiscipline:'Ski Cross'}] as Athlete['competitions'],approvedQuotaContexts:[{nationCode:'AUS',discipline:'Ski Cross',gender:'M'}],...extra});
const booking=(athlete:Athlete,id='booking',countsAsSingle=true):RoomBooking=>({id,countsAsSingle,hotel:{id:'hotel',name:'Hotel',accommodationType:'STANDARD'},roomType:{id:'double',name:'DZ',maxPersons:2},roomNumber:id,checkInDate:'2027-03-14',checkOutDate:'2027-03-20',occupants:[{athlete}]} as unknown as RoomBooking);
const quotaUsage=(people:Athlete[]):OfficialQuotaUsage=>({nationCode:'AUS',discipline:'Ski Cross',gender:'M',singleRoomsAllowed:0,singleRoomAllocations:people.map(athlete=>({personId:athlete.id,status:athlete.singleRoomQuotaExemptReason?'EXEMPT':'APPROVED_EXTRA',context:['AUS','Ski Cross','M']}))} as OfficialQuotaUsage);
test('SPECIAL shows Ja in the shared overview/export rows without single-room approval',()=>{
 const p=person({accommodationRateCategory:'SPECIAL'});const before=structuredClone(p);
 assert.equal(createListRows([p],[])[0].surcharge,'Mehrpreis vorhanden');
 assert.equal(createListRows([p],[])[0].specialRateSurcharge,'Mehrpreis vorhanden');
 assert.equal(createListRows([p],[])[0].approvedExtraSingleSurcharge,'Kein bekannter Mehrpreis');
 assert.deepEqual(accommodationSurcharge(p),{applicable:true,hasAccommodationSurcharge:true,surchargeReasons:['SPECIAL_RATE']});
 assert.deepEqual(p,before);assert.equal(p.single_room_status,'NONE');
});
test('current APPROVED_EXTRA context and countsAsSingle activate the list surcharge',()=>{
 const active=approvedPerson();const room=booking(active);const usage=[quotaUsage([active])];
 const row=createListRows([active],[room],[],usage)[0];
 assert.equal(row.surcharge,'Mehrpreis vorhanden');assert.equal(row.approvedExtraSingleSurcharge,'Mehrpreis vorhanden');
 assert.deepEqual(row.segments.map(segment=>segment.approvedExtraSingleSurcharge),['Mehrpreis vorhanden']);
 assert.deepEqual(accommodationSurcharge(active,true).surchargeReasons,['APPROVED_EXTRA_SINGLE']);
 const dispositionIds=new Set(evaluateAllQuotaGroups(usage,quotaAssignmentsFromBookings([room])).flatMap(group=>group.people.filter(entry=>entry.additionalCost).map(entry=>entry.personId)));
 assert.equal(dispositionIds.has(active.id),row.approvedExtraSingleSurcharge==='Mehrpreis vorhanden');
});
test('historical approval without current context and non-single use stay inactive',()=>{
 const historical=approvedPerson({approvedQuotaContexts:[]});
 const historicalRow=createListRows([historical],[booking(historical)],[],[quotaUsage([historical])])[0];
 assert.equal(historicalRow.singleRoomSpecialStatus,'Mehrpreis genehmigt');
 assert.equal(historicalRow.approvedExtraSingleSurcharge,'Kein bekannter Mehrpreis');assert.equal(historicalRow.surcharge,'Kein bekannter Mehrpreis');
 const double=approvedPerson({id:'double'});
 const doubleRow=createListRows([double],[booking(double,'double-booking',false)],[],[quotaUsage([double])])[0];
 assert.equal(doubleRow.approvedExtraSingleSurcharge,'Kein bekannter Mehrpreis');assert.equal(doubleRow.surcharge,'Kein bekannter Mehrpreis');
});
test('STANDARD without approval remains Nein, including absent metadata',()=>{
 assert.equal(createListRows([person({accommodationRateCategory:'STANDARD'})],[])[0].surcharge,'Kein bekannter Mehrpreis');
 assert.equal(createListRows([person()],[])[0].surcharge,'Kein bekannter Mehrpreis');
 assert.deepEqual(accommodationSurcharge(null),{applicable:true,hasAccommodationSurcharge:false,surchargeReasons:[]});
});
test('both reasons remain separately represented without changing approval state',()=>{
 const p=approvedPerson({accommodationRateCategory:'SPECIAL'});
 const row=createListRows([p],[booking(p)],[],[quotaUsage([p])])[0];
 assert.deepEqual(accommodationSurcharge(p,true).surchargeReasons,['SPECIAL_RATE','APPROVED_EXTRA_SINGLE']);
 assert.equal(row.specialRateSurcharge,'Mehrpreis vorhanden');assert.equal(row.approvedExtraSingleSurcharge,'Mehrpreis vorhanden');assert.equal(row.surcharge,'Mehrpreis vorhanden');
 assert.equal(p.single_room_status,'APPROVED_EXTRA');
});

test('quota exemptions and NO_ROOM never activate an accommodation surcharge',()=>{
 for(const reason of ['WORLD_CHAMPION','OTHER'] as const){
  const p=approvedPerson({id:reason,singleRoomQuotaExemptReason:reason});
  const row=createListRows([p],[booking(p,reason)],[],[quotaUsage([p])])[0];
  assert.equal(row.approvedExtraSingleSurcharge,'Kein bekannter Mehrpreis');assert.equal(row.surcharge,'Kein bekannter Mehrpreis');
 }
 const noRoom=approvedPerson({id:'no-room',accommodationRequirement:'NO_ROOM',accommodationRateCategory:'SPECIAL'});
 const row=createListRows([noRoom],[booking(noRoom,'no-room')],[],[quotaUsage([noRoom])])[0];
 assert.equal(row.surcharge,'—');assert.equal(row.specialRateSurcharge,'—');assert.equal(row.approvedExtraSingleSurcharge,'—');
});

test('multiple memberships and booking segments produce one person summary and segment-specific surcharge',()=>{
 const p=approvedPerson({competitions:[{quotaDiscipline:'Ski Cross'},{quotaDiscipline:'Ski Cross'}] as Athlete['competitions']});
 const rooms=[booking(p,'single',true),booking(p,'double',false)];
 const usage=[quotaUsage([p])];
 const row=createListRows([p],rooms,[],usage)[0];
 assert.equal(evaluateAllQuotaGroups(usage,quotaAssignmentsFromBookings(rooms)).flatMap(group=>group.people).length,1);
 assert.equal(row.approvedExtraSingleSurcharge,'Mehrpreis vorhanden');assert.equal(row.surcharge,'Mehrpreis vorhanden');
 assert.deepEqual(row.segments.map(segment=>[segment.bookingId,segment.countsAsSingle,segment.approvedExtraSingleSurcharge,segment.surcharge]),[
  ['double',false,'Kein bekannter Mehrpreis','Kein bekannter Mehrpreis'],['single',true,'Mehrpreis vorhanden','Mehrpreis vorhanden'],
 ]);
});

test('list and detail share approved, pending and unavailable surcharge evidence', () => {
 const approved=approvedPerson({id:'approved'});
 const pending=approvedPerson({id:'pending',single_room_status:'PENDING_APPROVAL',accommodationRateCategory:'SPECIAL'});
 const rooms=[booking(approved,'a'),booking(pending,'b')];
 const quotas=[quotaUsage([approved,pending])];
 quotas[0].singleRoomAllocations![1].status='PENDING';
 const evidence=accommodationSurchargeEvidence(rooms,quotas);
 const list=createListRows([approved,pending],rooms,[],quotas);
 assert.equal(list[0].surcharge,'Mehrpreis vorhanden');
 assert.equal(list[1].surcharge,'Mehrpreis vorhanden · EZ-Klärung offen');
 for (const [index, athlete] of [approved,pending].entries()) {
   assert.equal(list[index].surcharge,accommodationSurchargeLabel(athlete,evidence.get(athlete.id)));
 }
 assert.equal(accommodationSurchargeLabel(person(),null),'Mehrpreis / Genehmigung ungeklärt');
 assert.equal(createListRows([pending],[])[0].surcharge,'Mehrpreis vorhanden · EZ-Klärung offen');
});
