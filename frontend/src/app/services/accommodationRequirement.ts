export const requiresAccommodation = (person?: { accommodationRequirement?: string | null } | null) => person?.accommodationRequirement !== 'NO_ROOM' && person?.accommodationRequirement !== 'NO_DISPO' && person?.accommodationRequirement !== 'UNRESOLVED';
export const requirementLabel = (value?:string|null) => value==='UNRESOLVED' ? 'Unterkunftsbedarf offen' : value==='NO_DISPO' ? 'Nicht einplanen' : value==='NO_ROOM' ? 'Kein Zimmer benötigt' : 'Unterkunft benötigt';
export const requirementSourceLabel = (value?:string) => value==='MANUAL' ? 'Manuell' : value==='IMPORT' ? 'Import' : 'Standardvorgabe';

export const operativeRoomTypeOptions = [
  {value: 'Single', label: 'Einzelzimmer'},
  {value: 'Double shared', label: 'Doppelzimmer gemeinsam'},
  {value: 'Double alone', label: 'Doppelzimmer allein'},
] as const;

export function isOperativeRoomType(value?: string | null): value is typeof operativeRoomTypeOptions[number]['value'] {
  return operativeRoomTypeOptions.some(option => option.value === value);
}
