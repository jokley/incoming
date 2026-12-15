import type { ImportSession } from '../data/importSessions.ts';
import type { FisImportConfirmResult } from '../types.ts';

export function apiResponseError(body: unknown, fallback: string): Error {
  if (body && typeof body === 'object') {
    const fields = body as Record<string,unknown>;
    const message = typeof fields.message === 'string' ? fields.message
      : typeof fields.error === 'string' ? fields.error : fallback;
    // Preserve structured validation fields for existing callers.
    return Object.assign(new Error(message), fields);
  }
  return new Error(typeof body === 'string' && body.trim() ? body : fallback);
}

/** Render the actual server evidence, including failures before a draft can be opened. */
export function importErrorMessage(error: unknown, fallback: string): string {
  const message = error instanceof Error ? error.message : fallback;
  if (!error || typeof error !== 'object' || !('error' in error) || error.error !== 'IMPORT_SHARED_PERSON_CONFLICT' || !('details' in error)) return message;
  return [message, ...sharedConflictEvidence(error.details)].join('\n');
}

export function sharedConflictEvidence(raw: unknown): string[] {
  if (!raw || typeof raw !== 'object') return [];
  const details = raw as {personName?: string; fields?: string[]; sources?: Array<{family: string; versionId?: number; row?: number; values?: Record<string, unknown>}>; nextAction?: string};
  const labels: Record<string, string> = {
    firstname: 'Vorname', lastname: 'Nachname', nationCode: 'Nation', gender: 'Geschlecht', function: 'Funktion',
    arrivalDate: 'Anreise', departureDate: 'Abreise', checkInDate: 'Anreise (Room List)', checkOutDate: 'Abreise (Room List)',
    roomType: 'Zimmertyp', sharedWithName: 'Zimmerpartner', person1Name: 'Person der Zimmerzeile', person2Name: 'Zimmerpartner',
    accommodationRequirement: 'Unterkunftsbedarf', accommodationRateCategory: 'Unterkunftstarif',
    competitionIds: 'Competition-Zuordnung', singleRoomQuotaExemptReason: 'EZ-Sonderstatus',
    accommodationRequirementOverrides: 'Geprüfter Unterkunftsbedarf', accommodationRateOverrides: 'Geprüfter Tarif',
    operativeAccommodationOverrides: 'Geprüfte Aufenthaltsdaten', arrival_date: 'Anreise', departure_date: 'Abreise',
    room_type: 'Zimmertyp', shared_with_name: 'Zimmerpartner', accommodation_requirement: 'Unterkunftsbedarf',
    accommodation_rate_category: 'Unterkunftstarif', lateCheckout: 'Späte Abreise', firstMeal: 'Erste Mahlzeit', lastMeal: 'Letzte Mahlzeit', specialMeal: 'Sonderverpflegung',
  };
  const label = (field: string) => labels[field] ?? field;
  const value = (raw: unknown) => raw == null || raw === '' ? 'Nicht angegeben' : typeof raw === 'boolean' ? (raw ? 'Ja' : 'Nein') : String(raw);
  return [details.personName && `Person: ${details.personName}`,
    details.fields?.length && `Betroffene Felder: ${details.fields.map(label).join(', ')}`,
    ...(details.sources ?? []).map(source => [source.family, source.versionId != null && `Quellversion ${source.versionId}`, source.row != null && `Zeile ${source.row}`].filter(Boolean).join(' · ') +
      (source.values ? `: ${Object.entries(source.values).map(([field, raw]) => `${label(field)} = ${value(raw)}`).join('; ')}` : '')),
    details.nextAction && `Nächster Schritt: ${details.nextAction}`].filter((line): line is string => typeof line === 'string' && Boolean(line));
}

export const recheckConnectionMessage = 'Importprüfung konnte nicht abgeschlossen werden. Bitte den aktuellen Importstatus neu laden und prüfen, bevor Sie die Aktion erneut ausführen.';

export function requireSuccessfulApiResponse(response: Pick<Response,'ok'|'statusText'> & { status?: number }, body: unknown, connectionMessage?: string): void {
  if (response.ok) return;
  if (response.status === 413) throw new Error('Die Datei überschreitet die Uploadgrenze des Servers oder eines vorgeschalteten Proxys (HTTP 413).');
  if ((!body || typeof body !== 'object') && [502, 503, 504].includes(response.status ?? 0)) {
    throw new Error(connectionMessage ?? 'Der Server ist vorübergehend nicht erreichbar. Bitte den aktuellen Status prüfen.');
  }
  if (typeof body === 'string' && body.trimStart().startsWith('<')) {
    throw new Error(connectionMessage ?? 'Der Server konnte die Anfrage nicht abschließen. Bitte den aktuellen Status prüfen.');
  }
  throw apiResponseError(body, `API Error: ${response.statusText}`);
}

export function requireImportConfirmation(body: unknown): FisImportConfirmResult {
  if (!body || typeof body !== 'object') throw new Error('Ungültige Importantwort: Erfolgsdaten fehlen.');
  const result = body as Partial<FisImportConfirmResult>;
  if (result.success !== true) throw apiResponseError(body, 'Import fehlgeschlagen: Erfolgsbestätigung fehlt.');
  if (!result.summary || !['peopleCreated','peopleUpdated','fisRoomsImported'].every(key => {
    const value = (result.summary as unknown as Record<string,unknown>)[key];
    return typeof value === 'number' && Number.isFinite(value) && value >= 0;
  })) throw new Error('Ungültige Importantwort: Erfolgsdaten fehlen.');
  return result as FisImportConfirmResult;
}

export function importConfirmationMessage(body: unknown): string {
  const result = requireImportConfirmation(body);
  return `Import erfolgreich: ${result.summary.peopleCreated} neu, ${result.summary.peopleUpdated} aktualisiert, ${result.summary.peopleUnchanged ?? 0} unverändert, ${result.summary.peopleWithheld ?? 0} zurückgestellt, ${result.summary.peopleRemoved ?? 0} entfernt. ${result.summary.dispositionsChanged ?? 0} Dispositionen geändert.`;
}

/** Read before retrying; a lost HTTP response is not proof that the write failed. */
export async function archiveImportSessionChecked(
  session: Pick<ImportSession,'id'|'currentVersionId'>,
  source: {
    getImportSession: (id: string) => Promise<ImportSession>;
    archiveImportSession: (id: string, versionId: string|null) => Promise<ImportSession>;
  },
): Promise<ImportSession> {
  const read = async () => {
    const current = await source.getImportSession(session.id);
    if (!current || current.id !== session.id) throw new Error('Ungültige Sessionantwort.');
    return current;
  };
  let current: ImportSession;
  try { current = await read(); }
  catch { throw new Error('Serverstatus konnte nicht geprüft werden. Bitte Verbindung prüfen und erneut versuchen. Es wurde kein weiterer Abschlussaufruf gesendet.'); }
  if (current.status === 'ARCHIVED') return current;
  if (current.currentVersionId !== session.currentVersionId) throw new Error('Es gibt eine neuere Importversion. Bitte die Warteschlange aktualisieren und den Abschluss erneut bestätigen.');
  try {
    const archived = await source.archiveImportSession(session.id, session.currentVersionId);
    if (archived?.id !== session.id || archived.status !== 'ARCHIVED') throw new Error('Abschluss wurde nicht bestätigt.');
    return archived;
  } catch (error) {
    try { current = await read(); }
    catch { throw new Error('Abschlussstatus derzeit unklar. Bitte Verbindung prüfen und erneut versuchen; vor einem weiteren Abschluss wird der Serverstatus erneut geprüft.'); }
    if (current.status === 'ARCHIVED') return current;
    throw error;
  }
}
