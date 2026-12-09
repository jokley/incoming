/** UI-only label; official FIS values remain unchanged in data and API calls. */
export function previewEventGroupLabel(groups?: string[]): string {
  return groups?.join(', ') || '—';
}

/** Presentation aliases for existing sport/family values, never a quota mapping.
 * Unknown values remain visible; Competition identities and Event Groups are untouched. */
export function sportAreaValue(sport?: string | null): 'Snowboard' | 'Freestyle' | null {
  return sport === 'Snowboard' ? 'Snowboard'
    : ['Freestyle', 'Freeski', 'Freestyle Ski'].includes(sport || '') ? 'Freestyle' : null;
}

export function sportAreaLabel(sport?: string | null): string {
  return sportAreaValue(sport) === 'Freestyle' ? 'Freestyle / Freeski' : sport || '—';
}

export function competitionDisplayName(name?: string | null): string {
  if (!name) return '';
  return name.replace(/^(?:Men's|Women's)\s+/i, '').replace(/^Mixed\s+/i, '');
}

/** UI-only discipline label; filter values remain the canonical API values. */
export function disciplineDisplayName(name?: string | null): string {
  return competitionDisplayName(name)
    .replace(/^(?:Snowboard|Freeski|Ski)\s+(?=(?:Big Air|Halfpipe|Slopestyle)$)/i, '');
}

export function matchesDisciplineMembership(
  discipline: string | null | undefined,
  quotaDisciplines: string[] | undefined,
  filter: string,
): boolean {
  if (!filter) return true;
  return (quotaDisciplines || []).includes(filter);
}

export function matchesDisciplineAndGender(
  person: { discipline?: string | null; quotaDisciplines?: string[]; gender?: string | null },
  disciplineFilter: string,
  genderFilter: string,
): boolean {
  const gender = person.gender?.trim().toUpperCase();
  const normalizedGender = gender?.startsWith('M') ? 'M'
    : gender?.startsWith('F') || gender?.startsWith('W') ? 'F' : gender || '';
  return matchesDisciplineMembership(person.discipline, person.quotaDisciplines, disciplineFilter)
    && (!genderFilter || normalizedGender === genderFilter);
}

export function competitionDisplayList(names?: Array<string | null> | null, fallback?: string | null): string {
  const values = names?.filter((name): name is string => Boolean(name)) || [];
  return (values.length ? values : fallback ? [fallback] : [])
    .map(competitionDisplayName)
    .join(' • ');
}

export type CompetitionMembership = { name: string; displayName?: string; sport?: string | null; family?: string | null };

const teamBaseNames = new Map([
  ['Aerials Team', 'Aerials'],
  ['Snowboard Cross Team', 'Snowboard Cross'],
  ['Ski Cross Team', 'Ski Cross'],
  ['Dual Moguls Team', 'Dual Moguls'],
]);

/** UI aliases for catalogued events. Parallel Team has no single base event. */
export function competitionBaseName(membership: CompetitionMembership): string {
  const name = competitionDisplayName(membership.displayName || membership.name).trim();
  if (name === 'Slopestyle' && (membership.sport ?? membership.family) === 'Snowboard') return 'Snowboard Slopestyle';
  return teamBaseNames.get(name) ?? (name === 'Snowboard Slopestyle' ? name : disciplineDisplayName(name));
}

export function competitionBaseNames(memberships?: readonly CompetitionMembership[]) {
  return [...new Set(memberships?.map(competitionBaseName).filter(Boolean))];
}

export function competitionSummary(memberships?: readonly CompetitionMembership[]) {
  const bases = competitionBaseNames(memberships);
  return bases.length > 1 ? 'Multi' : bases[0] ?? '';
}

/** Exact source names for tooltips and details, with no legacy or quota fallback. */
export function competitionMembershipList(memberships?: readonly CompetitionMembership[]) {
  return [...new Set(memberships?.map(item => item.name).filter(Boolean))].join(' · ');
}

export function competitionSearchText(memberships?: readonly CompetitionMembership[]): string {
  return [...competitionBaseNames(memberships), ...(memberships ?? []).flatMap(item =>
    [item.name, item.displayName ?? ''])].join(' ');
}

export const listDisciplines = ['Aerials', 'Big Air', 'Halfpipe', 'Moguls', 'Parallel', 'Ski Cross', 'Slopestyle', 'Snowboard Cross'];
export const listSportAreas = ['Snowboard', 'Freestyle'].map(value => ({value, label: sportAreaLabel(value)}));
export const listGenderOptions = [
  {value:'M', label:'Männlich'}, {value:'W', label:'Weiblich'}, {value:'–', label:'Nicht angegeben'},
];

export function listGender(value?: string | null): string {
  const normalized = value?.trim().toUpperCase();
  if (normalized === 'M' || normalized === 'MALE') return 'M';
  if (normalized === 'W' || normalized === 'F' || normalized === 'FEMALE') return 'W';
  return '–';
}

export const membershipSportArea = (membership: CompetitionMembership) =>
  sportAreaValue(membership.family === undefined ? membership.sport : membership.family);

/** Operational grouping for person lists and disposition. Membership IDs remain canonical. */
export function dispositionCompetitionGroup(membership: CompetitionMembership): string {
  const base = competitionBaseName(membership);
  if (base === 'Dual Moguls' || base === 'Moguls Team') return 'Moguls';
  if (['Parallel Giant Slalom', 'Parallel Slalom', 'Parallel Team'].includes(base)) return 'Parallel';
  return disciplineDisplayName(base);
}

export function dispositionCompetitionSummary(memberships?: readonly CompetitionMembership[]): string {
  const groups = [...new Set(memberships?.map(dispositionCompetitionGroup).filter(Boolean))];
  return groups.length > 3 ? 'Multi' : groups.join(' · ');
}

export function dispositionCompetitionSearchText(memberships?: readonly CompetitionMembership[]): string {
  return (memberships ?? []).flatMap(item =>
    [dispositionCompetitionGroup(item), item.name, item.displayName ?? '']).join(' ');
}
