import { matchesCompetitionSelection } from '../services/athleteCompetitionFilters.ts';
import { requiresAccommodation } from '../services/accommodationRequirement.ts';
import { explicitRoomRequest } from '../services/assignmentPresentation.ts';
import { bookingInventoryId, buildHotelRiskRows, inventoryRoomCategory } from '../services/planningCalculations.ts';
import {stayWindowDeviationText,stayWindowHotelNote} from '../services/stayWindow.ts';
import { personAccommodation } from '../services/personAccommodation.ts';
import { accommodationSurchargeEvidence, accommodationSurchargeLabel } from '../services/accommodationSurcharge.ts';
import type { Athlete, Hotel, RoomBooking } from '../types';
import type { OfficialQuotaUsage } from '../services/fisRules';
import { isEvaluatedAsSingle, singleRoomSpecialStatusLabel } from '../services/quotaEvaluation.ts';
import { athleteWorkCategory, type WorkCategory } from '../services/workflowStatus.ts';
import { competitionBaseNames, dispositionCompetitionGroup, listGender, listSportAreas, membershipSportArea, competitionDisplayList, competitionMembershipList, previewEventGroupLabel } from '../services/competitionPresentation.ts';

export type ListKind = 'none' | 'hotels' | 'nations' | 'disciplines' | 'roles' | 'contingents';

export type ListSegment = Pick<ListRow, 'bookingId' | 'hotelId' | 'hotel' | 'contingent' | 'room' | 'roomType' | 'arrival' | 'departure' | 'roommate' | 'roomNote' | 'quotaEvaluation' | 'stayWindow' | 'hotelStayNote' | 'eventPeriod' | 'allowedStay' | 'assessedStay' | 'surcharge' | 'specialRateSurcharge' | 'approvedExtraSingleSurcharge'> & { countsAsSingle: boolean };

export interface ListRow {
  id: string;
  segments: ListSegment[];
  hotelId: string;
  bookingId: string;
  hotel: string;
  contingent: string;
  room: string;
  roomType: string;
  roomWish: 'EZ' | 'DZ' | '—';
  roomNote?: string;
  name: string;
  nation: string;
  gender: string;
  sportArea: string;
  competitions?: Athlete['competitions'];
  compactDiscipline?: string;
  discipline: string;
  eventGroups?: string;
  competitionNames?: string;
  competitionLabel?: string;
  competitionBases?: string[];
  role: string;
  stayWindow?: string;
  hotelStayNote?:string;
  eventPeriod?:string;
  allowedStay?:string;
  assessedStay?:string;
  arrival: string;
  departure: string;
  firstMeal: string;
  lastMeal: string;
  specialMeal: string;
  lateCheckout: string;
  surcharge: string;
  specialRateSurcharge: string;
  approvedExtraSingleSurcharge: string;
  accommodationRequirement?: string;
  accommodationStatus?: string;
  singleRoomSpecialStatus: string;
  fisAccommodationDeviation?: string;
  quotaEvaluation: 'EZ' | 'DZ' | '—';
  roommate: string;
  athleteRemark: string;
  internalNote: string;
  assigned: boolean;
  workCategory: WorkCategory;
  importChanged: boolean;
  roomChanged: boolean;
  singleRoomPending: boolean;
}

export type FilterSelection = string | readonly string[];
export const selectedValues = (value: FilterSelection): readonly string[] => typeof value === 'string' ? (value ? [value] : []) : value;
const matchesFilter = (value: FilterSelection, ...options: string[]) => !value.length || options.some(option => selectedValues(value).includes(option));
export const formatListDates = (value: string) => value.replace(/\b(\d{4})-(\d{2})-(\d{2})\b/g, '$3.$2.$1');

export interface ListFilters {
  search: string;
  athleteRemark: string;
  internalNote: string;
  selection: string;
  discipline: FilterSelection;
  gender?: FilterSelection;
  sportArea?: FilterSelection;
  nation: FilterSelection;
  role: FilterSelection;
  hotel: FilterSelection;
  status: FilterSelection;
  hint: FilterSelection;
  movement: FilterSelection;
  period: FilterSelection;
  assignedOnly: boolean;
}

export interface ContingentRow {
  id: string;
  hotelId: string;
  hotel: string;
  roomType: string;
  region: string;
  contactPerson: string;
  phone: string;
  email: string;
  comment: string;
  availableFrom: string;
  availableUntil: string;
  totalRooms: number;
  totalBeds: number;
  hasHalfBoard: boolean;
  hasSR: boolean;
}

export interface ContingentFilters {
  search: string;
  hotel: FilterSelection;
  roomType: FilterSelection;
  region: FilterSelection;
  halfBoard: boolean;
  skiRoom: boolean;
}

export interface HotelContactRow {
  id: string;
  hotel: string;
  location: string;
  contactPerson: string;
  phone: string;
  email: string;
  comment: string;
  region: string;
  hasHalfBoard: boolean;
  hasSR: boolean;
  contingents: number;
  totalRooms: number;
  totalBeds: number;
  inventoryPeriods: string;
  assignedBookings: number;
  assignedPersons: number;
  peakRooms: number | null;
  peakPersons: number | null;
  peakBlockedBeds: number | null;
  peakBedrooms?: number | null;
  apartmentExceptionDays?: number;
}

export function summarizeHotelContactRows(rows: ReadonlyArray<Pick<HotelContactRow, 'assignedBookings' | 'totalRooms' | 'totalBeds'>>) {
  // Peaks and distinct people per hotel must not be summed across hotel changes.
  return rows.reduce((sum,row)=>({bookings:sum.bookings+row.assignedBookings,
    rooms:sum.rooms+row.totalRooms,beds:sum.beds+row.totalBeds}),{bookings:0,rooms:0,beds:0});
}

const value = (entry?: string | null) => entry?.trim() || '—';
const iso = (entry?: string | null) => entry?.slice(0, 10) || '';
const roomTypeCode = (type: RoomBooking['roomType']) =>
  type?.apartmentLayout || /^APP\b/i.test(type?.name ?? '') ? 'APP'
    : type?.name.match(/\b(?:EZ|DZ|[34]BZ)\b/i)?.[0].toUpperCase() || inventoryRoomCategory(type) || 'ZI';

function displayRooms(bookings: RoomBooking[]) {
  const names = new Map<string, string>();
  const counters = new Map<string, number>();
  const numbers = new Map<string, number>();
  const roomNumber = (booking: RoomBooking) => {
    const raw = booking.roomNumber?.trim();
    const planned = raw?.match(/^(?:Zimmer|Slot)\s+(\d+)$/i);
    return planned ? String(Number(planned[1])) : raw;
  };
  const ordered = [...bookings].sort((a, b) => (roomNumber(a) ?? '').localeCompare(roomNumber(b) ?? '', 'de', {numeric: true})
    || a.id.localeCompare(b.id));
  for (const booking of ordered) {
    if (booking.hotel.accommodationType === 'EXTERNAL') {
      names.set(booking.id, 'Extern');
      continue;
    }
    const code = roomTypeCode(booking.roomType);
    const group = JSON.stringify([booking.hotel.id, code]);
    const raw = roomNumber(booking);
    const identity = JSON.stringify([group, booking.roomType?.id, raw ?? null, raw ? null : booking.id]);
    let number = numbers.get(identity);
    if (number === undefined) {
      number = (counters.get(group) ?? 0) + 1;
      counters.set(group, number);
      numbers.set(identity, number);
    }
    const bedroom = booking.bedroomIndex ? ` · Schlafraum ${booking.bedroomIndex}`
      : booking.roomType?.apartmentLayout ? ' · Schlafraum ungeklärt' : '';
    names.set(booking.id, `${code}${String(number).padStart(2, '0')}${bedroom}`);
  }
  return names;
}

/** Read-only hotel master-data projection for the event contact directory. */
export function createHotelContactRows(hotels: Hotel[], bookings: RoomBooking[] = []): HotelContactRow[] {
  const risks=buildHotelRiskRows(hotels,bookings);
  return hotels.map(hotel => {
    const inventories = hotel.accommodationType==='EXTERNAL'?[]:hotel.roomInventories || [];
    const assigned=[...new Map(bookings.filter(b=>b.hotel.id===hotel.id).map(b=>[b.id,b])).values()];
    const daily=risks.find(row=>row.hotel.id===hotel.id)?.daily || [];
    const peak=(key:'occupiedRooms'|'occupiedBeds'|'blockedBeds'|'occupiedBedrooms')=>hotel.accommodationType==='EXTERNAL'?null
      : daily.reduce((max,day)=>Math.max(max,day[key]),0);
    return { id: hotel.id, hotel: hotel.name, location: value(hotel.location), region: value(hotel.region), contactPerson: value(hotel.contactPerson), phone: value(hotel.phone), email: value(hotel.email), comment: value(hotel.comment), hasHalfBoard: inventories.some(inventory => inventory.hasHalfBoard), hasSR: inventories.some(inventory => inventory.hasSR), contingents: inventories.length,
      // Agreement sums describe inventory entries, never simultaneous room supply.
      totalRooms:inventories.reduce((sum,i)=>sum+i.roomCount,0),
      totalBeds:inventories.reduce((sum,i)=>sum+i.roomCount*i.roomType.maxPersons,0),
      inventoryPeriods:[...new Set([...inventories].sort((a,b)=>a.availableFrom.localeCompare(b.availableFrom)||a.id.localeCompare(b.id))
        .map(i=>`${i.roomType.name}: ${iso(i.availableFrom)}–${iso(i.availableUntil)}`))].join(' · ') || '—',
      assignedBookings:assigned.length,assignedPersons:new Set(assigned.flatMap(b=>b.occupants.map(o=>o.athlete.id))).size,
      peakRooms:peak('occupiedRooms'),peakPersons:peak('occupiedBeds'),peakBlockedBeds:peak('blockedBeds'),
      peakBedrooms:peak('occupiedBedrooms'),apartmentExceptionDays:daily.filter(day=>day.apartmentExceptions).length,
    };
  }).sort((a,b)=>a.hotel.localeCompare(b.hotel,'de'));
}

/** Creates the one shared, read-only projection consumed by every list and export. */
export function createListRows(athletes: Athlete[], bookings: RoomBooking[], hotels: Hotel[] = [], quotaUsage: OfficialQuotaUsage[] = []): ListRow[] {
  const surchargeEvidence = accommodationSurchargeEvidence(bookings, quotaUsage);
  const inventoriesByHotelAndRoomType = new Map<string, NonNullable<Hotel['roomInventories']>>();
  hotels.forEach(hotel => (hotel.roomInventories || []).forEach(inventory => {
    const key = `${hotel.id}/${inventory.roomType.id}`;
    const entries = inventoriesByHotelAndRoomType.get(key) || [];
    entries.push(inventory);
    inventoriesByHotelAndRoomType.set(key, entries);
  }));
  const assignments = new Map<string, Array<{ booking: RoomBooking; roommate: string }>>();
  const displayRoomByBooking = displayRooms(bookings);
  const sortedBookings = [...bookings].sort((a,b) => iso(a.checkInDate).localeCompare(iso(b.checkInDate))
    || iso(a.checkOutDate).localeCompare(iso(b.checkOutDate)) || a.hotel.name.localeCompare(b.hotel.name,'de') || a.id.localeCompare(b.id));
  sortedBookings.forEach((booking) => booking.occupants.forEach((occupant) => {
    const roommate = booking.occupants
      .filter((candidate) => candidate.athlete.id !== occupant.athlete.id)
      .map((candidate) => `${candidate.athlete.firstname} ${candidate.athlete.lastname}`.trim())
      .join(', ');
    const entries = assignments.get(occupant.athlete.id) || [];
    if (!entries.some(entry => entry.booking.id === booking.id)) entries.push({ booking, roommate });
    assignments.set(occupant.athlete.id, entries);
  }));

  return athletes.map((athlete) => {
    const personAssignments = assignments.get(athlete.id) || [];
    const segments: ListSegment[] = personAssignments.map(({booking,roommate}) => {
      const occupant = booking.occupants.find(o=>o.athlete.id===athlete.id)?.athlete;
      const surchargeLabel = (reason?: 'SPECIAL_RATE' | 'APPROVED_EXTRA_SINGLE') =>
        accommodationSurchargeLabel({...athlete, accommodationRateCategory: occupant?.accommodationRateCategory ?? athlete.accommodationRateCategory},
          booking.countsAsSingle ? surchargeEvidence.get(athlete.id) : undefined, reason);
      const assessment=occupant?.stayWindow;
      const explicit = bookingInventoryId(booking);
      const inventory=inventoriesByHotelAndRoomType.get(`${booking.hotel.id}/${booking.roomType?.id}`)?.find(item =>
        explicit ? item.id === explicit :
          (!booking.checkInDate || item.availableUntil >= iso(booking.checkInDate))
            && (!booking.checkOutDate || item.availableFrom <= iso(booking.checkOutDate)));

      return {bookingId:booking.id,hotelId:booking.hotel.id,hotel:value(booking.hotel.name),
        contingent:`${booking.hotel.name} → ${inventory?.roomType.name || (booking.hotel.accommodationType==='EXTERNAL'?'Extern':booking.roomType?.name)}${inventory ? ` · ${iso(inventory.availableFrom)}–${iso(inventory.availableUntil)}` : ''}`,
        room:displayRoomByBooking.get(booking.id) || '—',
        roomNote:booking.apartmentException ? `Bestätigte Apartmentausnahme (${booking.apartmentException.rules.join(', ')})` : undefined,
        roomType:value(booking.hotel.accommodationType==='EXTERNAL'?'Extern':booking.roomType?.name || athlete.roomType),
        arrival:iso(booking.checkInDate),departure:iso(booking.checkOutDate),
        countsAsSingle:Boolean(booking.countsAsSingle),quotaEvaluation:isEvaluatedAsSingle(booking)?'EZ':'DZ',roommate:value(roommate || athlete.sharedWithName),
        surcharge:surchargeLabel(),specialRateSurcharge:surchargeLabel('SPECIAL_RATE'),approvedExtraSingleSurcharge:surchargeLabel('APPROVED_EXTRA_SINGLE'),
        stayWindow:assessment?stayWindowDeviationText(assessment):'Bewertung nicht verfügbar',hotelStayNote:stayWindowHotelNote(assessment),
        eventPeriod:assessment?.eventStart?`${assessment.eventStart} – ${assessment.eventEnd}`:'',
        allowedStay:assessment?.allowedStart?`${assessment.allowedStart} – ${assessment.allowedEnd} (Abreise)`:'',
        assessedStay:assessment?.intervals?.map(i=>`${i.checkInDate} – ${i.checkOutDate}`).join(' · ') || (assessment?.arrivalDate?`${assessment.arrivalDate} – ${assessment.departureDate}`:''),
      };
    });
    const firstSegment = segments[0];
    const roomWish = explicitRoomRequest(athlete.roomType);
    const compactDisciplines = [...new Set(athlete.competitions?.map(dispositionCompetitionGroup).filter(Boolean))];
    const surchargeLabel = (reason?: 'SPECIAL_RATE' | 'APPROVED_EXTRA_SINGLE') =>
      accommodationSurchargeLabel(athlete, surchargeEvidence.get(athlete.id), reason);
    const assessment=segments.length===1?personAssignments[0].booking.occupants.find(o=>o.athlete.id===athlete.id)?.athlete.stayWindow??athlete.stayWindow:athlete.stayWindow;
    return {
      id: athlete.id,
      segments,
      hotelId: firstSegment?.hotelId || '',
      bookingId: firstSegment?.bookingId || '',
      hotel: firstSegment?.hotel || '—',
      contingent: firstSegment?.contingent || '—',
      accommodationRequirement: athlete.accommodationRequirement || 'REQUIRED',
      accommodationStatus: personAccommodation(athlete).label,
      room: firstSegment?.room || (athlete.accommodationRequirement==='UNRESOLVED'?'Unterkunftsbedarf offen':athlete.accommodationRequirement==='NO_DISPO'?'Nicht einplanen':athlete.accommodationRequirement==='NO_ROOM'?'Kein Zimmer benötigt':'—'),
      roomType: firstSegment?.roomType || value(athlete.roomType),
      roomWish: roomWish === 'EZ' || roomWish === 'DZ' ? roomWish : '—',
      name: `${athlete.lastname}, ${athlete.firstname}`,
      nation: value(athlete.nationCode),
      gender: listGender(athlete.gender),
      competitions: athlete.competitions,
      sportArea: listSportAreas.filter(option => athlete.competitions?.some(item =>
        membershipSportArea(item) === option.value)).map(option => option.label).join(' · ') || '–',
      compactDiscipline: compactDisciplines.join(' · '),
      discipline: value(competitionDisplayList(athlete.disciplines, athlete.discipline)),
      eventGroups: previewEventGroupLabel(athlete.quotaDisciplines),
      competitionNames: competitionMembershipList(athlete.competitions),
      competitionLabel: compactDisciplines.length > 1 ? 'Multi' : compactDisciplines[0] ?? '',
      competitionBases: competitionBaseNames(athlete.competitions),
      role: value(athlete.function),
      stayWindow: stayWindowDeviationText(assessment),
      hotelStayNote:stayWindowHotelNote(assessment),
      eventPeriod: assessment?.eventStart?`${assessment.eventStart} – ${assessment.eventEnd}`:'',
      allowedStay: assessment?.allowedStart?`${assessment.allowedStart} – ${assessment.allowedEnd} (Abreise)`:'',
      assessedStay: assessment?.intervals?.map(i=>`${i.checkInDate} – ${i.checkOutDate}`).join(' · ') || (assessment?.arrivalDate?`${assessment.arrivalDate} – ${assessment.departureDate}`:''),
      arrival: firstSegment?.arrival ?? iso(athlete.arrivalDate),
      departure: firstSegment?.departure ?? iso(athlete.departureDate),
      firstMeal: value(athlete.firstMeal),
      lastMeal: value(athlete.lastMeal),
      specialMeal: value(athlete.specialMeal),
      lateCheckout: athlete.lateCheckout ? 'Ja' : 'Nein',
      surcharge: surchargeLabel(),
      specialRateSurcharge: surchargeLabel('SPECIAL_RATE'),
      approvedExtraSingleSurcharge: surchargeLabel('APPROVED_EXTRA_SINGLE'),
      singleRoomSpecialStatus: singleRoomSpecialStatusLabel(
        athlete.single_room_status, athlete.singleRoomQuotaExemptReason),
      fisAccommodationDeviation: athlete.hasFisAccommodationDeviation
        ? athlete.fisAccommodationDeviationReasons?.join(', ') || 'Ja' : '',
      quotaEvaluation: firstSegment?.quotaEvaluation || '—',
      roommate: firstSegment?.roommate || value(athlete.sharedWithName),
      athleteRemark: value(athlete.additionalItems),
      internalNote: value(athlete.internalNote),
      assigned: Boolean(firstSegment),
      workCategory: athleteWorkCategory(athlete),
      importChanged: Boolean(athlete.importChangeTypes?.length || athlete.hasPendingRoomlistReview),
      roomChanged: Boolean(athlete.importChangeTypes?.some(type => type === 'ROOMMATE_CHANGED' || type === 'HOTEL_CHANGED' || type === 'ROOM_DEMAND_CHANGED')),
      singleRoomPending: requiresAccommodation(athlete) && athlete.single_room_status === 'PENDING_APPROVAL',
    };
  });
}

export function filterListRows(rows: ListRow[], kind: ListKind, filters: ListFilters) {
  const query = filters.search.trim().toLocaleLowerCase('de');
  const bySegment = kind === 'hotels' || kind === 'contingents' || Boolean(filters.hotel.length);
  const hints = selectedValues(filters.hint);
  const movements = selectedValues(filters.movement);
  const periods = selectedValues(filters.period);
  const today = new Date();
  today.setUTCHours(0, 0, 0, 0);
  const tomorrow = new Date(today); tomorrow.setUTCDate(today.getUTCDate() + 1);
  const week = new Date(today); week.setUTCDate(today.getUTCDate() + 7);
  const candidates = bySegment ? segmentListRows(rows) : rows;
  return candidates.filter((row) => {
    if (filters.assignedOnly && !row.assigned) return false;
    const selection = kind === 'hotels' ? row.hotel : kind === 'nations' ? row.nation : kind === 'disciplines' ? (row.competitionLabel || '—') : kind === 'roles' ? row.role : row.contingent;
    if (filters.selection && selection !== filters.selection) return false;
    if (!matchesCompetitionSelection(row, selectedValues(filters.discipline), selectedValues(filters.sportArea ?? ''))
      || !matchesFilter(filters.gender ?? '', row.gender)
      || !matchesFilter(filters.nation, row.nation) || !matchesFilter(filters.role, row.role)
      || !matchesFilter(filters.hotel, row.hotel) || !matchesFilter(filters.status, row.workCategory)) return false;
    if (hints.length) {
      const flags: Record<string, boolean> = {
        internal: row.internalNote !== '—', athlete: row.athleteRemark !== '—',
        import: row.importChanged, 'room-change': row.roomChanged,
        'fis-deviation': Boolean(row.fisAccommodationDeviation),
        'single-room': row.quotaEvaluation === 'EZ' || row.segments.some(segment => segment.countsAsSingle) || row.singleRoomPending,
        surcharge: row.surcharge.startsWith('Mehrpreis vorhanden'),
        'without-room': !row.assigned && requiresAccommodation(row), 'no-room': row.accommodationRequirement === 'NO_ROOM',
        'no-dispo': row.accommodationRequirement === 'NO_DISPO',
      };
      if (!hints.some(hint => flags[hint])) return false;
    }
    if (movements.length && !(row.segments.length ? row.segments : [row]).some(segment =>
      movements.some(movement => {
        const date = movement === 'arrival' ? segment.arrival : segment.departure;
        if (!date) return false;
        const day = new Date(`${date}T00:00:00Z`);
        return !periods.length || periods.some(period =>
          period === 'today' ? +day === +today : period === 'tomorrow' ? +day === +tomorrow : day >= today && day < week);
      }))) return false;
    if (filters.athleteRemark && !row.athleteRemark.toLocaleLowerCase('de').includes(filters.athleteRemark.trim().toLocaleLowerCase('de'))) return false;
    if (filters.internalNote && !row.internalNote.toLocaleLowerCase('de').includes(filters.internalNote.trim().toLocaleLowerCase('de'))) return false;
    return !query || [...Object.values(row),...row.segments.flatMap(segment=>Object.values(segment))].some((item) => String(item).toLocaleLowerCase('de').includes(query));
  });
}

export function segmentListRows(rows: ListRow[]): ListRow[] {
  return rows.flatMap(row=>row.segments.length?row.segments.map(segment=>({...row,...segment,segments:[segment]})):[row]);
}

export function groupListRows(rows: ListRow[], kind: ListKind) {
  const groups = new Map<string, ListRow[]>();
  (kind==='hotels'||kind==='contingents'?segmentListRows(rows):rows).forEach((row) => {
    const primary = kind === 'none' ? 'Alle Personen' : kind === 'hotels' ? row.hotel : kind === 'nations' ? row.nation : kind === 'disciplines' ? (row.competitionLabel || '—') : kind === 'roles' ? row.role : row.contingent;
    if (!groups.has(primary)) groups.set(primary, []);
    groups.get(primary)!.push(row);
  });
  return [...groups].sort(([a], [b]) => a.localeCompare(b, 'de')).map(([label, entries]) => ({
    label,
    count: new Set(entries.map(row=>row.id)).size,
    rows: entries.sort((a, b) => {
      const section = kind === 'hotels' || kind === 'contingents'
        ? a.room.localeCompare(b.room, 'de', { numeric: true })
        : a.discipline.localeCompare(b.discipline, 'de');
      return section || a.name.localeCompare(b.name, 'de');
    }),
  }));
}

/** Agreed inventory entries with their actual intervals; assignments have no inventory FK. */
export function createContingentRows(hotels: Hotel[]): ContingentRow[] {
  return hotels.filter(h=>h.accommodationType!=='EXTERNAL').flatMap((hotel) => (hotel.roomInventories || []).map((inventory) => {
    return {
      id: inventory.id,
      hotelId: hotel.id,
      hotel: hotel.name,
      roomType: inventory.roomType.name,
      region: hotel.region || '—',
      contactPerson: value(hotel.contactPerson),
      phone: value(hotel.phone),
      email: value(hotel.email),
      comment: value(inventory.comment),
      availableFrom: iso(inventory.availableFrom),
      availableUntil: iso(inventory.availableUntil),
      totalRooms:inventory.roomCount,
      totalBeds:inventory.roomCount*inventory.roomType.maxPersons,
      hasHalfBoard: Boolean(inventory.hasHalfBoard),
      hasSR: Boolean(inventory.hasSR),
    };
  })).sort((a, b) => a.hotel.localeCompare(b.hotel, 'de') || a.roomType.localeCompare(b.roomType, 'de') || a.availableFrom.localeCompare(b.availableFrom));
}

export function filterContingentRows(rows: ContingentRow[], filters: ContingentFilters) {
  const query = filters.search.trim().toLocaleLowerCase('de');
  return rows.filter(row => {
    if (!matchesFilter(filters.hotel, row.hotel)) return false;
    if (!matchesFilter(filters.roomType, row.roomType)) return false;
    if (!matchesFilter(filters.region, row.region)) return false;
    if (filters.halfBoard && !row.hasHalfBoard) return false;
    if (filters.skiRoom && !row.hasSR) return false;
    return !query || [row.hotel, row.roomType, row.region, row.comment].some(value => value.toLocaleLowerCase('de').includes(query));
  });
}
