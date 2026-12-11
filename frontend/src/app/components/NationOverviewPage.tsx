import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router';
import { usePermissions } from '../auth/AuthProvider';
import { groupImportSessions, IMPORT_SESSION_STATUS, type NationOverview } from '../data/importSessions';
import { ContentCard, EmptyState, InfoPanel, PageHeader, SplitPageLayout } from '../design-system';
import { useActiveEvent } from '../events/ActiveEventProvider';
import { api } from '../services/api';

const date = new Intl.DateTimeFormat('de-AT', { dateStyle: 'medium', timeZone: 'Europe/Vienna' });
const coverage = [
  ['fullyAssigned', 'FULLY_ASSIGNED', 'Vollständig'],
  ['partiallyAssigned', 'PARTIALLY_ASSIGNED', 'Teilweise'],
  ['unassigned', 'UNASSIGNED', 'Nicht disponiert'],
  ['conflicts', 'CONFLICT', 'Konflikte'],
] as const;
const linkClass = 'font-semibold text-[var(--ops-primary)] underline underline-offset-2';

export function NationOverviewPage() {
  const { eventId } = useActiveEvent();
  const { canManageImports } = usePermissions();
  const [result, setResult] = useState<{event: typeof eventId; data?: NationOverview; error?: string}>();
  const [search, setSearch] = useState('');
  useEffect(() => {
    if (!eventId) return;
    let current = true;
    api.getNationOverview().then(
      data => { if (current) setResult({event: eventId, data}); },
      error => { if (current) setResult({event: eventId, error: error.message || 'Nationen konnten nicht geladen werden.'}); },
    );
    return () => { current = false; };
  }, [eventId]);
  const data = result?.event === eventId ? result?.data : undefined;
  const nations = useMemo(() => data ? groupImportSessions(data.sessions, Object.keys(data.nations))
    .sort((a, b) => a.nation.localeCompare(b.nation, 'de')) : [], [data]);
  const visible = nations.filter(({nation}) => nation.toLowerCase().includes(search.trim().toLowerCase()));
  const error = result?.event === eventId ? result?.error : undefined;
  return <SplitPageLayout className="space-y-3">
    <PageHeader title="Nationenübersicht" actions={canManageImports
      ? <Link className={linkClass} to="/import?area=Import">Dateien importieren</Link> : undefined} />
    {!eventId ? <EmptyState title="Kein Event ausgewählt" /> : error ? <InfoPanel tone="error" title="Nationen konnten nicht geladen werden">{error}</InfoPanel>
      : !data ? <p role="status">Nationen werden geladen …</p> : <>
        <input aria-label="Nation suchen" placeholder="Nation suchen …" value={search}
          onChange={event => setSearch(event.target.value)}
          className="w-full max-w-sm rounded-lg border border-[var(--ops-border)] bg-[var(--ops-surface-raised)] px-3 py-2" />
        {!visible.length && <EmptyState title={search ? 'Keine Nation gefunden' : 'Keine Nationen vorhanden'} />}
        <div className="grid gap-3 lg:grid-cols-2 2xl:grid-cols-3">
          {visible.map(({nation, rows, draft, imported}) => {
            const session = draft ?? imported ?? rows[0];
            const lastImport = imported?.importedAt;
            const questions = rows.filter(item => item.documentedOpenQuestions && !['ARCHIVED', 'CANCELLED', 'REPLACED'].includes(item.status));
            const row = data.nations[nation];
            const people = `/athletes?nation=${encodeURIComponent(nation)}`;
            const review = session && `/import?sessionId=${encodeURIComponent(session.id)}`;
            const hasQuota = Boolean(row && (row.quotaContexts || row.athleteQuotaContexts || row.pendingSingleRooms));
            return <ContentCard key={nation} surface="raised" className="space-y-3 p-4 text-sm">
              <h2 className="text-lg font-bold"><Link className={linkClass} to={people}>{nation || 'Ohne Nation'}</Link>
                <span className="ml-3 text-sm font-normal">{row?.people ?? 0} Personen</span></h2>
              <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-2">
                <dt className="font-semibold">Import</dt>
                <dd>{session && review ? <Link className={linkClass} to={review}>
                  {IMPORT_SESSION_STATUS[session.status]}{session.hasOpenSubmissions ? ' · Teilmeldung offen' : ''}
                  {session.hasWithheldPeople ? ' · Personen zurückgestellt' : ''}
                </Link> : <span>Keine Importsession</span>}
                  <div>{lastImport ? `Letzter Import ${date.format(new Date(lastImport))}` : imported ? 'Erfolgreicher Import ohne Datum' : 'Noch kein erfolgreicher Import'}</div>
                </dd>
                <dt className="font-semibold">Klärungen</dt>
                <dd className="flex flex-wrap gap-x-3 gap-y-1">
                  {!!row?.unresolved && <Link className={linkClass} to={people + '&status=accommodation-clarification'}>{row.unresolved} Unterkunft offen</Link>}
                  {questions.map(item => <Link key={item.id} className={linkClass}
                    to={`/import?sessionId=${encodeURIComponent(item.id)}&area=Aufgaben`}>{item.documentedOpenQuestions} dokumentierte Rückfragen</Link>)}
                  {review && !!(session?.errors || session?.warnings) && <Link className={linkClass} to={review + '&area=Aufgaben'}>{session?.errors ?? 0} Fehler · {session?.warnings ?? 0} Warnungen</Link>}
                  {!(row?.unresolved || questions.length || session?.errors || session?.warnings) && 'Keine erfasst'}
                </dd>
                <dt className="font-semibold">Quoten</dt>
                <dd className="flex flex-wrap gap-x-3 gap-y-1">
                  {data.quotaUnavailable ?? (hasQuota && !(row?.officialsOver || row?.athleteQuotaIssues || row?.pendingSingleRooms)
                    ? row?.approvedContexts ? 'Mit genehmigten Ausnahmen' : 'Im Rahmen' : !hasQuota ? 'Keine bewerteten Kontexte' : null)}
                  {!!row?.officialsOver && <Link className={linkClass} to={review ? review + '&area=Übersicht' : people}>{row.officialsOver} Officials-Limits überschritten</Link>}
                  {!!row?.athleteQuotaIssues && <Link className={linkClass} to={review ? review + '&area=Übersicht' : people}>{row.athleteQuotaIssues} Athletenquoten prüfen</Link>}
                  {!!row?.pendingSingleRooms && <Link className={linkClass} to={review ? review + '&area=Aufgaben' : people}>{row.pendingSingleRooms} Personen ohne geklärte EZ-Deckung</Link>}
                  {!!session?.pendingDecisions && review && <Link className={linkClass} to={review + '&area=Aufgaben'}>{session.pendingDecisions} offene Entscheidungen</Link>}
                  {!!row?.inapplicableApprovals && <Link className={linkClass} to={row.approvalReviewId ? '/import?decisionId=' + row.approvalReviewId : people}>{row.inapplicableApprovals} Personen mit nicht anwendbarer EZ-Genehmigung</Link>}
                </dd>
                <dt className="font-semibold">Unterkunft</dt>
                <dd className="flex flex-wrap gap-x-3 gap-y-1">
                  <Link className={linkClass} to={people + '&coverage=required'}>{row?.required ?? 0} mit Bedarf</Link>
                  {coverage.map(([key, status, label]) => <Link className={linkClass} key={key}
                    to={people + '&coverage=' + status}>{row?.[key] ?? 0} {label}</Link>)}
                </dd>
              </dl>
            </ContentCard>;
          })}
        </div>
      </>}
  </SplitPageLayout>;
}
