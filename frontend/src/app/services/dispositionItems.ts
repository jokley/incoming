import { explicitRoomRequest } from './assignmentPresentation.ts';
import { requiresAccommodation } from './accommodationRequirement.ts';
import type { AccommodationInterval, AssignmentGridHotel, RoomBookingUnit, RoomBookingUnitOccupant } from '../types.ts';

export type DispositionItem = RoomBookingUnit & {openPeriod:AccommodationInterval;canAssign:boolean;previous:string[]};
export const periodLabel=(interval:AccommodationInterval)=>[interval.checkInDate,interval.checkOutDate].map(value=>value?.slice(5).split('-').reverse().join('.') ?? '—').join('–');
export const dispositionItemId=(ids:string[],period:AccommodationInterval)=>`need:${[...ids].sort().join(',')}:${period.checkInDate}:${period.checkOutDate}`;

/** Presentation adapter only. Every period is copied from backend coverage. */
export function dispositionItems(units:RoomBookingUnit[],hotels:AssignmentGridHotel[],includeAssigned=false):DispositionItem[] {
  const people=new Map<string,{person:RoomBookingUnitOccupant;unit:RoomBookingUnit}>();
  units.forEach(unit=>unit.occupants.filter(person=>requiresAccommodation(person) && person.accommodationCoverage?.coverageStatus!=='NO_ROOM').forEach(person=>people.set(person.athleteId,{person,unit})));
  units=units.map(unit=>({...unit,occupants:unit.occupants.filter(person=>people.has(person.athleteId))})).filter(unit=>unit.occupants.length>0);
  const used=new Set<string>(),items:DispositionItem[]=[];
  const add=(ids:string[],period:AccommodationInterval,canAssign=true)=>{
    const records=ids.map(id=>people.get(id)!);
    if(records.some(value=>!value))return;
    const occupants=records.map(({person})=>{
      const section=person.operativeStaySegments?.find(row=>period.checkInDate && period.checkOutDate
        && row.checkInDate<=period.checkInDate && period.checkOutDate<=row.checkOutDate);
      return section ? {...person,roomType:section.roomType,sharedWithName:section.sharedWithName,
        ...(section.accommodationRateCategory ? {accommodationRateCategory:section.accommodationRateCategory, accommodationRateSource:'MANUAL' as const} : {}),
        arrivalDate:period.checkInDate,departureDate:period.checkOutDate} : person;
    });
    const base=records[0].unit;
    const splitRoomType = occupants[0].operativeStaySegments?.length ? occupants[0].roomType : undefined;
    const category = explicitRoomRequest(splitRoomType);
    const roomCategory = category === 'EZ' ? 'ez' : category === 'DZ' ? 'dz' : undefined;
    const previous=Array.from(new Set(occupants.flatMap(p=>p.accommodationCoverage?.segments.map(s=>`${periodLabel(s)} · ${s.hotelName ?? '—'}`) ?? [])));
    items.push({...base,unitId:dispositionItemId(ids,period),sourceRowKey:base.unitId,occupants,
      ...(splitRoomType ? {roomType:splitRoomType, roomCategoryLabel:roomCategory,
        roomTypeLabel:roomCategory === 'ez' ? 'single' : roomCategory === 'dz' ? 'double' : 'unknown'} : {}),
      checkInDate:period.checkInDate,checkOutDate:period.checkOutDate,openPeriod:period,canAssign,previous,
      occupantCount:ids.length,isFullyAssigned:false,assignedBookingId:null,
      assignmentWarnings:canAssign ? [] : base.assignmentWarnings});
    ids.forEach(id=>used.add(dispositionItemId([id],period)));
  };
  const common=(ids:string[],start?:string|null)=>{
    if(ids.some(id=>!people.has(id) || people.get(id)?.person.operativeStaySegments?.length))return;
    const first=people.get(ids[0])?.person.accommodationCoverage;
    if(!first || ids.length!==2 || ids.some(id=>people.get(id)?.person.accommodationCoverage?.coverageStatus==='CONFLICT'))return;
    first.openIntervals.forEach(period=>{
      if(start && period.checkInDate!==start)return;
      if(ids.some(id=>used.has(dispositionItemId([id],period))))return;
      if(ids.every(id=>people.get(id)?.person.accommodationCoverage?.openIntervals.some(p=>p.checkInDate===period.checkInDate && p.checkOutDate===period.checkOutDate))) add(ids,period);
    });
  };
  // A retained shared booking is persistent context, not a new roommate preference.
  const bookings=hotels.flatMap(h=>[...h.slots.flatMap(s=>s.bookings),...(h.externalBookings ?? []).map(b=>({bookingId:b.id,checkOutDate:b.checkOutDate,occupants:b.occupants.map(o=>({athleteId:o.athlete.id}))}))]).sort((a,b)=>(b.checkOutDate ?? '').localeCompare(a.checkOutDate ?? '') || a.bookingId.localeCompare(b.bookingId));
  bookings.forEach(b=>common(b.occupants.map(p=>p.athleteId),b.checkOutDate));
  units.filter(u=>u.occupants.length===2).forEach(u=>common(u.occupants.map(p=>p.athleteId)));
  people.forEach(({person})=>{
    const coverage=person.accommodationCoverage;
    if(!coverage)return;
    if(includeAssigned && coverage.coverageStatus==='FULLY_ASSIGNED') {
      const base=people.get(person.athleteId)!.unit;
      items.push({...base,unitId:`assigned:${person.athleteId}`,occupants:[person],occupantCount:1,
        openPeriod:coverage.overallInterval,canAssign:false,isFullyAssigned:true,
        assignedBookingId:coverage.segments[0]?.bookingId??base.assignedBookingId,
        previous:coverage.segments.map(s=>`${periodLabel(s)} · ${s.hotelName??'—'}`)});
      return;
    }
    if(coverage.coverageStatus==='CONFLICT') {add([person.athleteId],coverage.overallInterval,false);return;}
    coverage.openIntervals.forEach(period=>{
      if(!used.has(dispositionItemId([person.athleteId],period)))add([person.athleteId],period);
    });
  });
  return items.sort((a,b)=>(a.checkInDate ?? '').localeCompare(b.checkInDate ?? '') || a.unitId.localeCompare(b.unitId));
}

export function itemContainsPeople(item:DispositionItem,ids:string[],period?:AccommodationInterval) {
  return ids.some(id=>item.occupants.some(p=>p.athleteId===id)) && (!period || (item.checkInDate===period.checkInDate && item.checkOutDate===period.checkOutDate));
}
