import type { Athlete } from '../types.ts';
import { dispositionCompetitionGroup, listDisciplines, listSportAreas, membershipSportArea, type CompetitionMembership } from './competitionPresentation.ts';

export type CompetitionFilterGroup = {
  value: string; label: string; count: number;
  competitionIds: string[]; competitionNames: string[]; sports: string[];
};

export function competitionFilterGroups(athletes: Pick<Athlete,'id'|'competitions'>[]): CompetitionFilterGroup[] {
  const groups = new Map<string,{ids:Set<string>;names:Set<string>;sports:Set<string>;people:Set<string>}>();
  for (const athlete of athletes) for (const competition of athlete.competitions ?? []) {
    const label = dispositionCompetitionGroup(competition);
    if (!listDisciplines.includes(label)) continue;
    const group = groups.get(label) ?? {ids:new Set<string>(),names:new Set<string>(),sports:new Set<string>(),people:new Set<string>()};
    group.ids.add(competition.id); group.names.add(competition.name);
    const area = membershipSportArea(competition);
    if (area) group.sports.add(area);
    group.people.add(athlete.id);
    groups.set(label,group);
  }
  return [...groups].map(([label,group])=>({value:label,label,count:group.people.size,
    competitionIds:[...group.ids],competitionNames:[...group.names],sports:[...group.sports]}))
    .sort((a,b)=>a.label.localeCompare(b.label,'de'));
}

export function competitionGroupSelected(group: CompetitionFilterGroup, selected: string[]): boolean {
  return [group.value,...group.competitionIds,...group.competitionNames].some(value=>selected.includes(value));
}

export function toggleCompetitionGroup(group: CompetitionFilterGroup, selected: string[]): string[] {
  const others = selected.filter(value=>value !== group.value && !group.competitionIds.includes(value) && !group.competitionNames.includes(value));
  return competitionGroupSelected(group,selected) ? others : [...others,group.value];
}

export function matchesCompetitionSelection(
  athlete: {competitions?: readonly (CompetitionMembership & {id?: string})[]},
  selected: readonly string[], area: string | readonly string[] = '',
): boolean {
  const areas = typeof area === 'string' ? (area ? [area] : []) : area;
  if (!selected.length && !areas.length) return true;
  return Boolean(athlete.competitions?.some(c =>
    (!areas.length || areas.some(value => membershipSportArea(c) === value))
    && (!selected.length || selected.some(value =>
      value === c.id || value === c.name || value === dispositionCompetitionGroup(c)))));
}

/** Existing family keys; every concrete membership participates, each person once. */
export function sportAreaOptions(athletes: Pick<Athlete,'id'|'competitions'>[], selected: string[] = []) {
  return listSportAreas.map(option => ({ ...option,
    count: new Set(athletes.filter(person => matchesCompetitionSelection(person, selected, option.value)).map(person => person.id)).size }));
}
