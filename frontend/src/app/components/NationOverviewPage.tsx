import { lazy, Suspense, type ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { groupImportSessions, IMPORT_SESSION_STATUS, type ImportQueueSession, type NationOverview } from '../data/importSessions';
import { ContentCard, EmptyState, InfoPanel, PageHeader, SectionHeader, SplitPageLayout, StatusChip } from '../design-system';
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

const Athletes = lazy(() => import('./Athletes').then(module => ({default: module.Athletes})));

type Tab = 'overview' | 'people' | 'import';
const tabs = [['overview', 'Übersicht'], ['people', 'Personen'], ['import', 'Import']] as const;
const filters = ['Alle Nationen', 'Offene Aufgaben', 'Nicht vollständig importiert'] as const;

export function nationWorkspaceHref(nation: string, tab: Tab, extra: Record<string, string> = {}) {
  return `/import?${new URLSearchParams({nation, tab, ...extra})}`;
}

export function NationOverviewPage({ renderImport }: {
  renderImport: (sessions: ImportQueueSession[], nation: string | undefined, sessionId: string | undefined, refresh: () => void) => ReactNode;
}) {
  const { eventId } = useActiveEvent();
  const [params] = useSearchParams();
  const [result, setResult] = useState<{event: typeof eventId; data?: NationOverview; error?: string}>();
  const [revision, setRevision] = useState(0);
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<typeof filters[number]>('Alle Nationen');
  const currentHref = params.size ? `/import?${params}` : '/import';
  const requestedSession = params.get('sessionId');
  const decision = params.get('decisionId');
  const legacyImport = ['area', 'nation', 'sessionId', 'decisionId', 'personKey'].some(key => params.has(key));
  const tab = tabs.find(([key]) => key === params.get('tab'))?.[0] ?? (legacyImport ? 'import' : 'overview');

  useEffect(() => {
    if (!eventId) return;
    let current = true;
    api.getNationOverview().then(
      data => { if (current) setResult({event: eventId, data}); },
      error => { if (current) setResult(last => ({event: eventId, data: last?.event === eventId ? last.data : undefined,
        error: error.message || 'Nationen konnten nicht geladen werden.'})); },
    );
    return () => { current = false; };
  }, [eventId, revision]);
  const data = result?.event === eventId ? result?.data : undefined;
  const error = result?.event === eventId ? result?.error : undefined;
  const nations = useMemo(() => data ? groupImportSessions(data.sessions, Object.keys(data.nations))
    .sort((a, b) => a.nation.localeCompare(b.nation, 'de')).map(group => {
      const row = data.nations[group.nation];
      const session = group.draft ?? group.imported ?? group.rows[0];
      const questions = group.rows.filter(item => item.documentedOpenQuestions
        && !['ARCHIVED', 'CANCELLED', 'REPLACED'].includes(item.status));
      return {...group, session, row, questions,
        open: questions.reduce((sum, item) => sum + (item.documentedOpenQuestions ?? 0), row?.unresolved ?? 0),
        quotaIssue: Boolean(row?.officialsOver || row?.athleteQuotaIssues || row?.pendingSingleRooms
          || row?.inapplicableApprovals || session?.pendingDecisions)};
    }) : [], [data]);
  const sessionNation = data?.sessions.find(session => session.id === requestedSession)?.nation;
  const activeNation = sessionNation ?? params.get('nation') ?? (legacyImport ? undefined : nations[0]?.nation);
  const active = nations.find(item => item.nation === activeNation);
  const visible = nations.filter(({nation, rows, draft, imported, session, open, quotaIssue, row}) => {
    if (filter === 'Offene Aufgaben' && !(draft || open || quotaIssue || session?.errors || session?.warnings || row?.conflicts)) return false;
    if (filter === 'Nicht vollständig importiert' && !draft && imported) return false;
    const term = search.trim().toLowerCase();
    return (nation || 'Ohne Nation').toLowerCase().includes(term)
      || rows.some(row => `${row.id} ${row.discipline ?? ''} ${row.uploadedBy ?? ''}`.toLowerCase().includes(term));
  });
  const sessionId = requestedSession ?? (decision ? undefined : active?.session?.id);
  const refresh = () => setRevision(value => value + 1);
  const workspace = useRef<HTMLDivElement>(null);
  useEffect(() => { if (workspace.current) workspace.current.scrollTop = 0; }, [tab, activeNation]);

  return <SplitPageLayout className="flex flex-col gap-3 space-y-0 lg:h-full lg:min-h-0">
    <PageHeader title="Nationenübersicht" className="shrink-0 [&_h1]:text-lg" />
    {data && error && <InfoPanel tone="warning" title="Nationsstatus konnte nicht aktualisiert werden">{error}</InfoPanel>}
    {!eventId ? <EmptyState title="Kein Event ausgewählt" /> : error && !data ? <InfoPanel tone="error" title="Nationen konnten nicht geladen werden">{error}</InfoPanel>
      : !data ? <p role="status">Nationen werden geladen …</p> :
      <div className="flex min-h-0 flex-1 flex-col items-stretch gap-3 lg:flex-row">
        <ContentCard surface="raised" className="flex shrink-0 flex-col overflow-hidden lg:w-72">
          <div className="shrink-0 space-y-2 border-b border-[var(--ops-divider)] p-3">
            <SectionHeader title={`Nationen (${nations.length})`} />
            <input aria-label="Nation suchen" placeholder="Nation suchen …" value={search}
              onChange={event => setSearch(event.target.value)}
              className="w-full rounded-lg border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)] px-3 py-2 text-sm" />
            <select aria-label="Nationen filtern" value={filter}
              onChange={event => setFilter(event.target.value as typeof filter)}
              className="w-full rounded-lg border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)] px-3 py-2 text-sm">
              {filters.map(option => <option key={option}>{option}</option>)}
            </select>
          </div>
          <nav aria-label="Nationenauswahl" className="max-h-40 min-h-0 space-y-2 overflow-y-auto p-3 lg:max-h-none lg:flex-1">
            {visible.map(({nation, row, session, open, quotaIssue}) =>
              <Link key={nation} to={nation === activeNation && tab === 'import' ? currentHref : nationWorkspaceHref(nation, tab)} aria-current={nation === activeNation ? 'true' : undefined}
                className={`block rounded-lg border px-3 py-2 text-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--ops-primary)] ${nation === activeNation
                  ? 'border-[var(--ops-primary)] bg-[var(--ops-tone-primary-surface)]' : 'border-[var(--ops-border)] hover:bg-[var(--ops-surface-elevated)]'}`}>
                <span className="flex items-baseline justify-between gap-2"><strong>{nation || 'Ohne Nation'}</strong>
                  <span>{row?.people ?? 0} Personen</span></span>
                <span className="my-1 flex flex-wrap gap-1 [&_svg]:hidden">
                  {open > 0 && <StatusChip tone="warning">{open} Klärungen</StatusChip>}
                  {!!session?.errors && <StatusChip tone="error">{session.errors} Fehler</StatusChip>}
                  {!!session?.warnings && <StatusChip tone="warning">{session.warnings} Warnungen</StatusChip>}
                  {quotaIssue && <StatusChip tone="warning">Quote prüfen</StatusChip>}
                </span>
                <AccommodationProgress row={row} />
              </Link>)}
            {!visible.length && <EmptyState title="Keine Nationen in diesem Filter" />}
          </nav>
        </ContentCard>
        <section aria-label="Nationsarbeitsbereich" className="flex min-w-0 flex-1 flex-col gap-3 lg:min-h-0 lg:overflow-hidden">
          <ContentCard surface="raised" className="shrink-0 px-4 pt-3">
            <h2 className="text-xl font-bold">{activeNation === undefined ? 'Nationsmeldung' : activeNation || 'Ohne Nation'}</h2>
            <nav aria-label="Nationsregister" className="mt-1 flex gap-4">
              {tabs.map(([key, label]) => {
                if (activeNation === undefined && key !== 'import') return null;
                const to = tab === key && key === 'import' ? currentHref
                  : activeNation === undefined ? '/import?area=Import' : nationWorkspaceHref(activeNation, key);
                return <Link key={key} to={to} aria-current={tab === key ? 'page' : undefined}
                  className={`border-b-2 px-1 py-2 text-sm font-semibold ${tab === key ? 'border-[var(--ops-primary)] text-[var(--ops-primary)]' : 'border-transparent'}`}>{label}</Link>;
              })}
            </nav>
          </ContentCard>
          <div ref={workspace} data-workspace-scroll className="min-w-0 lg:min-h-0 lg:flex-1 lg:overflow-y-auto">
          {tab === 'people' && activeNation !== undefined ? <Suspense fallback={<p role="status">Personen werden geladen …</p>}><Athletes embedded onSaved={refresh} /></Suspense>
            : tab === 'import' ? renderImport(data.sessions, activeNation, sessionId, refresh)
            : active ? <NationDetails data={data} entry={active} />
            : <EmptyState title="Keine Nation ausgewählt" />}
          </div>
        </section>
      </div>}
  </SplitPageLayout>;
}

function AccommodationProgress({ row }: { row?: NationOverview['nations'][string] }) {
  const required = row?.required ?? 0;
  if (!required) return null;
  const full = Math.min(row?.fullyAssigned ?? 0, required);
  const partial = Math.min(row?.partiallyAssigned ?? 0, required - full);
  return <span role="img" aria-label={`Unterkunft: ${full} vollständig, ${partial} teilweise disponiert, ${required} mit Bedarf`}
    title={`Unterkunft: ${full} vollständig, ${partial} teilweise disponiert von ${required}`}
    className="flex h-1.5 overflow-hidden rounded bg-[var(--ops-border)]">
    <span className="bg-[var(--ops-success)]" style={{width: `${100 * full / required}%`}} />
    <span className="bg-[var(--ops-warning)]" style={{width: `${100 * partial / required}%`}} />
  </span>;
}

function NationDetails({ data, entry }: { data: NationOverview; entry: ReturnType<typeof groupImportSessions>[number] & {
  session?: ImportQueueSession; questions: ImportQueueSession[]; row?: NationOverview['nations'][string];
} }) {
  const { nation, imported, session, questions, row } = entry;
  const lastImport = imported?.importedAt;
  const people = nationWorkspaceHref(nation, 'people');
  const review = session && nationWorkspaceHref(nation, 'import', {sessionId: session.id});
  const hasQuota = Boolean(row && (row.quotaContexts || row.athleteQuotaContexts || row.pendingSingleRooms));
  return <ContentCard surface="raised" className="space-y-3 p-4 text-sm">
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
          to={nationWorkspaceHref(nation, 'import', {sessionId: item.id, area: 'Übersicht'})}>{item.documentedOpenQuestions} dokumentierte Rückfragen</Link>)}
        {review && !!(session?.errors || session?.warnings) && <Link className={linkClass} to={review + '&area=Aufgaben'}>{[session?.errors && `${session.errors} Fehler`, session?.warnings && `${session.warnings} Warnungen`].filter(Boolean).join(' · ')}</Link>}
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
        {!!row?.inapplicableApprovals && <Link className={linkClass} to={row.approvalReviewId ? nationWorkspaceHref(nation, 'import', {decisionId: row.approvalReviewId}) : people}>{row.inapplicableApprovals} Personen mit nicht anwendbarer EZ-Genehmigung</Link>}
      </dd>
      <dt className="font-semibold">Unterkunft</dt>
      <dd className="flex flex-wrap gap-x-3 gap-y-1">
        <Link className={linkClass} to={people + '&coverage=required'}>{row?.required ?? 0} mit Bedarf</Link>
        {coverage.map(([key, status, label]) => <Link className={linkClass} key={key}
          to={people + '&coverage=' + status}>{row?.[key] ?? 0} {label}</Link>)}
      </dd>
    </dl>
  </ContentCard>;
}
