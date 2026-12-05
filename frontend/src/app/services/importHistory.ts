import type {ImportSession} from '../data/importSessions';

export type ImportHistoryEvent = ImportSession['history'][number];

/** Group only adjacent checks in the original audit order. Never cross a decision. */
export function groupImportHistory(history: ImportHistoryEvent[]): ImportHistoryEvent[][] {
  const groups: ImportHistoryEvent[][] = [];
  for (const event of [...history].reverse()) {
    const previous = groups.at(-1);
    if (event.type === 'RECHECKED' && !event.decisionId
        && previous?.[0].type === 'RECHECKED' && !previous[0].decisionId) previous.push(event);
    else groups.push([event]);
  }
  return groups;
}

export function importHistoryDocument(description?: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(description ?? '');
    return value !== null && typeof value === 'object' && !Array.isArray(value)
      ? value as Record<string, unknown> : null;
  } catch { return null; }
}

export function importHistoryTitle(event: ImportHistoryEvent, people: Map<string, string>): string {
  if (event.type === 'RECHECKED') return 'Meldung erneut geprüft';
  const document = importHistoryDocument(event.description);
  const title = event.type === 'IMPORTED' ? 'Import durchgeführt'
    : event.type === 'VERSION_RECEIVED' ? 'Excel-Dateien gespeichert' : event.title;
  const name = typeof document?.personKey === 'string' ? people.get(document.personKey) : undefined;
  const summary = document?.summary;
  const created = summary && typeof summary === 'object' && 'peopleCreated' in summary ? summary.peopleCreated : undefined;
  return `${title}${name ? ` · ${name}` : event.type === 'IMPORTED' && typeof created === 'number' ? ` · ${created} Personen angelegt` : ''}`;
}
