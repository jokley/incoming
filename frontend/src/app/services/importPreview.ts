import type { ImportSession } from '../data/importSessions.ts';
import { closedImportStatuses } from '../data/importSessions.ts';

export type FisUploadFile = {
  index: number; filename: string; nation: string;
  family: 'Snowboard' | 'Freestyle'; fileType: 'entries' | 'roomlist'; metadataFromFilename: boolean;
};
export const fisUploadSlot = (file: FisUploadFile) => `${file.family}:${file.fileType}`;

export function fisUploadPairs(files: File[], assignments: FisUploadFile[]) {
  if (!files.length || files.length > 4 || files.length !== assignments.length)
    throw new Error('Bitte bis zu vier FIS-Dateien zuordnen.');
  if (new Set(assignments.map(item => item.nation)).size !== 1)
    throw new Error('Bitte nur Dateien derselben Nation auswählen.');
  if (new Set(assignments.map(fisUploadSlot)).size !== assignments.length)
    throw new Error('Jede Dateizuordnung darf nur einmal belegt sein.');
  return (['Freestyle', 'Snowboard'] as const).flatMap(family => {
    const sources = assignments.filter(item => item.family === family);
    if (!sources.length) return [];
    const entries = sources.find(item => item.fileType === 'entries');
    const rooms = sources.find(item => item.fileType === 'roomlist');
    if (!entries || !rooms) throw new Error(`${family === 'Freestyle' ? 'Freestyle / Freeski' : family}: Entry List und Room List ergänzen.`);
    return [[files[entries.index], files[rooms.index]]];
  });
}

/** Opening an up-to-date joint review must preserve its approvals and version. */
export function nationReviewSelection(session: import('../data/importSessions.ts').ImportRecheckContext, force = false) {
  if (closedImportStatuses.has(session.status)) return undefined;
  const sources = session.submissions ?? [];
  if (!sources.length || session.preview?.replacementScope?.kind === 'FULL_NATION') return undefined;
  const selected = session.preview?.submissionSources;
  const current = selected && Object.keys(selected).length === sources.length
    && sources.every(source => String(selected[source.family]) === source.versionId);
  return force || !current || session.preview?.planStale || session.preview?.quotaRulesChanged
    ? {sourceVersionIds: sources.map(source => source.versionId)} : undefined;
}

export function previewFisSelection(files: File[], createSession: boolean, scope: 'AUTO'|'FULL_NATION') {
  if (files.length > 2 && !(files.length === 4 && createSession && scope === 'AUTO'))
    throw new Error('Bitte eine vollständige Teilmeldung oder beide Dateipaare zur gemeinsamen Nationsprüfung auswählen.');
  const form = new FormData();
  files.forEach(file => form.append('files', file));
  return form;
}

export function scheduleImportValidation<T>(validate: () => Promise<T>, apply: (result:T) => void,
  fail: (error: Error) => void, delay = 650) {
  let active = true;
  const timer = setTimeout(() => {
    void validate().then(result => { if (active) apply(result); }, error => { if (active) fail(error); });
  }, delay);
  return () => { active = false; clearTimeout(timer); };
}

/** Open dialogs display the latest canonical preview, including after crown mutations. */
export function currentPreviewDetail<T extends { title: string; rows?: unknown[][] }>(
  detail: T | null, rows: { people: NonNullable<T['rows']>; rooms: NonNullable<T['rows']>; quota: NonNullable<T['rows']>; athleteQuota?:NonNullable<T['rows']> },
): T | null {
  if (!detail) return null;
  const current = detail.title === 'Personen der Importvorschau' ? rows.people
    : detail.title === 'Zimmer der Importvorschau' ? rows.rooms
      : (detail.title === 'Quota & EZ' || detail.title === 'Officials & EZ-Quote') ? rows.quota : detail.title === 'Athleten-/Disziplinquote' ? rows.athleteQuota : undefined;
  return current ? { ...detail, rows: current } : detail;
}

export function canApproveSingleRoomSelection(selected: string[], maximum: number): boolean {
  return selected.length > 0 && selected.length <= maximum && new Set(selected).size === selected.length;
}

/** Every mutation uses the response's canonical preview for all open views. */
export function canonicalSessionState(session: ImportSession) {
  return { selected: session, preview: session.preview ?? null };
}
