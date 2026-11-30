import { evaluateAllQuotaGroups, quotaAssignmentsFromBookings } from './quotaEvaluation.ts';
import type { RoomBooking } from '../types';
import type { OfficialQuotaUsage } from './fisRules';
import { requiresAccommodation } from './accommodationRequirement.ts';
export type AccommodationSurchargeReason = 'SPECIAL_RATE' | 'APPROVED_EXTRA_SINGLE';
type SurchargePerson = {
  accommodationRequirement?: string | null;
  accommodationRateCategory?: string | null;
  single_room_status?: string | null;
};

/** Overview projection only: tariff and active single-room approval stay separate. */
export function accommodationSurcharge(person?: SurchargePerson | null, activeApprovedExtraSingle = false) {
  const surchargeReasons: AccommodationSurchargeReason[] = [];
  if (person?.accommodationRateCategory === 'SPECIAL') surchargeReasons.push('SPECIAL_RATE');
  if (activeApprovedExtraSingle) surchargeReasons.push('APPROVED_EXTRA_SINGLE');
  return { applicable: requiresAccommodation(person), hasAccommodationSurcharge: requiresAccommodation(person) && surchargeReasons.length > 0, surchargeReasons };
}

export function accommodationSurchargeEvidence(bookings: RoomBooking[], quotas: OfficialQuotaUsage[]) {
  const evidence = new Map<string, {approved: boolean; pending: boolean}>();
  for (const booking of bookings) {
    if (!booking.countsAsSingle) continue;
    for (const {athlete} of booking.occupants) evidence.set(athlete.id, {approved: false, pending: true});
  }
  const evaluations = new Map<string, {approved: boolean; pending: boolean}>();
  for (const group of evaluateAllQuotaGroups(quotas, quotaAssignmentsFromBookings(bookings))) {
    for (const person of group.people) {
      const current = evaluations.get(person.personId);
      evaluations.set(person.personId, {
        approved: Boolean(current?.approved || person.additionalCost),
        pending: Boolean(current?.pending || person.allocationStatus === 'PENDING' || !person.allocationStatus),
      });
    }
  }
  for (const [id, evaluation] of evaluations) {
    if (evidence.has(id)) evidence.set(id, evaluation);
  }
  return evidence;
}

export function accommodationSurchargeLabel(person: SurchargePerson | null | undefined,
  evidence?: {approved: boolean; pending: boolean} | null, reason?: AccommodationSurchargeReason) {
  const surcharge = accommodationSurcharge(person, evidence?.approved);
  if (person?.accommodationRequirement === 'UNRESOLVED') return 'Mehrpreis ungeklärt';
  if (!surcharge.applicable) return '—';
  const pending = evidence === null || evidence?.pending || (!evidence && person?.single_room_status === 'PENDING_APPROVAL');
  if (reason ? surcharge.surchargeReasons.includes(reason) : surcharge.hasAccommodationSurcharge) {
    return !reason && pending ? 'Mehrpreis vorhanden · EZ-Klärung offen' : 'Mehrpreis vorhanden';
  }
  if (reason !== 'SPECIAL_RATE' && pending) return 'Mehrpreis / Genehmigung ungeklärt';
  return 'Kein bekannter Mehrpreis';
}
