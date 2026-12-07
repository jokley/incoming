import { useEffect, useMemo, useState } from 'react';
import { Popover } from '@mui/material';
import { api } from '../services/api';
import { importHintCategories } from '../services/importHints';
import { Search, Trash2 } from 'lucide-react';
import { ContentCard, EmptyState, SectionHeader } from '../design-system';
import { completedImportStatuses, IMPORT_SESSION_STATUS, type ImportQueueSession, type ImportSession } from '../data/importSessions';

const filters = ['Offene Aufgaben', 'Nicht vollständig importiert', 'Alle Nationen'] as const;
const date = new Intl.DateTimeFormat('de-DE', {dateStyle:'short', timeZone:'Europe/Berlin'});

export function ImportQueue({ sessions, selectedId, onSelect, onClose, busy = false }: {
  sessions: ImportQueueSession[]; selectedId: string | null; busy?: boolean;
  onSelect: (session: ImportQueueSession, area?: 'Aufgaben') => void;
  onClose?: (session: ImportQueueSession) => void;
}) {
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<typeof filters[number]>('Offene Aufgaben');
  const nations = useMemo(() => {
    const byNation = new Map<string, ImportQueueSession[]>();
    for (const session of sessions) {
      const rows = byNation.get(session.nation) ?? [];
      rows.push(session);
      byNation.set(session.nation, rows);
    }
    return [...byNation].map(([nation, rows]) => {
      rows.sort((a,b) => b.uploadedAt.localeCompare(a.uploadedAt) || Number(b.id)-Number(a.id));
      const draft = rows.find(row => !completedImportStatuses.has(row.status) || row.status === 'IMPORTED' && (row.hasOpenSubmissions || row.hasWithheldPeople));
      const imported = rows.filter(row => row.importedAt || row.status === 'IMPORTED')
        .sort((a,b) => (b.importedAt ?? '').localeCompare(a.importedAt ?? ''))[0];
      const primary = draft ?? imported ?? rows[0];
      const unresolved = Math.max(...rows.map(row => row.unresolvedAccommodationCount ?? 0));
      const pending = draft?.pendingDecisions ?? (primary.status === 'IMPORTED' ? primary.pendingDecisions : 0);
      return {nation, rows, draft, imported, primary, unresolved, pending};
    });
  }, [sessions]);
  const query = search.trim().toLowerCase();
  const shown = nations.filter(({rows, draft, imported, unresolved, pending}) => {
    if (filter === 'Offene Aufgaben' && !draft && !unresolved && !pending) return false;
    if (filter === 'Nicht vollständig importiert' && !draft && imported) return false;
    return rows.some(row => `${row.id} ${row.nation} ${row.discipline ?? ''} ${row.uploadedBy}`.toLowerCase().includes(query));
  });
  return <ContentCard surface="raised" className="flex shrink-0 flex-col overflow-hidden xl:min-h-0 xl:w-[20rem]">
    <div className="shrink-0 space-y-3 border-b border-[var(--ops-divider)] p-4">
      <SectionHeader title={`Nationen (${nations.length})`} />
      <label className="flex items-center gap-2 rounded-lg border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)] px-3 py-2 focus-within:ring-2 focus-within:ring-[var(--ops-primary)]">
        <Search className="h-4 w-4 shrink-0 text-[var(--ops-text-subtle)]" />
        <input value={search} onChange={event => setSearch(event.target.value)} className="w-full bg-transparent text-sm outline-none" placeholder="Nation suchen …" aria-label="Importwarteschlange durchsuchen" />
      </label>
      <select aria-label="Nationen filtern" value={filter} onChange={event => setFilter(event.target.value as typeof filter)}
        className="w-full rounded-lg border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)] px-3 py-2 text-sm">
        {filters.map(option => <option key={option}>{option}</option>)}
      </select>
    </div>
    <div className="max-h-64 space-y-2 overflow-y-auto p-3 xl:max-h-none xl:min-h-0 xl:flex-1">
      {shown.map(({nation, rows, draft, imported, primary, unresolved, pending}) => {
        const active = rows.some(row => row.id === selectedId);
        const history = rows.filter(row => row.id !== primary.id);
        const canClose = Boolean(onClose && (!completedImportStatuses.has(primary.status) || primary.status === 'IMPORTED'));
        return <div key={nation} className={`relative rounded-lg border ${active ? 'border-[var(--ops-primary)] bg-[var(--ops-tone-primary-surface)]' : 'border-[var(--ops-border)]'}`}>
          <button type="button" disabled={busy} aria-current={active ? 'true' : undefined}
            className="block w-full rounded-lg px-3 py-2 pr-16 text-left hover:bg-[var(--ops-surface-elevated)]"
            onClick={() => onSelect(primary, !draft && (unresolved || pending) ? 'Aufgaben' : undefined)}>
            <strong>{nation}</strong>
            <span className="block text-xs text-[var(--ops-text-muted)]">
              {imported ? `Letzter Import${imported.importedAt ? ` · ${date.format(new Date(imported.importedAt))}` : ': abgeschlossen'}` : 'Noch kein erfolgreicher Import'}
            </span>
            {draft && <span className="mt-1 block text-xs">
              {draft.hasWithheldPeople ? 'Personen zurückgestellt' : draft.hasOpenSubmissions ? 'Teilmeldung offen' : IMPORT_SESSION_STATUS[draft.status]} · Prüfstand {draft.version}
              {draft.errors > 0 && ` · ${draft.errors} Fehler`}
            </span>}
            {pending > 0 && <span className="block text-xs">{pending} Entscheidungen offen</span>}
          </button>
          {unresolved > 0 && <button type="button" disabled={busy} className="ops-import-link mx-2 text-xs"
            onClick={() => onSelect(primary, 'Aufgaben')}>{unresolved} · Unterkunft im Bestand offen</button>}
          {onClose && canClose && <button type="button" disabled={busy} title="Importsession aus Warteschlange entfernen"
            aria-label={`Importsession ${nation} aus Warteschlange entfernen`} onClick={() => onClose(primary)}
            className="absolute right-2 top-2 rounded p-1 text-[var(--ops-text-muted)] hover:text-[var(--ops-error)]"><Trash2 className="h-4 w-4"/></button>}
          {primary.warnings > 0 && <QueueHintDetails session={primary} besideClose={canClose}/>}
          {history.length > 0 && <details className="mx-2 border-t border-[var(--ops-divider)] text-xs">
            <summary>Weitere Importsessions ({history.length})</summary>
            {history.map(row => <button key={row.id} type="button" disabled={busy} onClick={() => onSelect(row)}
              className="ops-import-link block text-left">IS-{row.id} · {IMPORT_SESSION_STATUS[row.status]} · Prüfstand {row.version}</button>)}
          </details>}
        </div>;
      })}
      {!shown.length && <EmptyState title={query ? 'Keine Nationen gefunden' : 'Keine Nationen in diesem Filter'} />}
    </div>
  </ContentCard>;
}

function QueueHintDetails({session,besideClose}:{session:ImportQueueSession;besideClose:boolean}) {
  const [anchor,setAnchor] = useState<HTMLButtonElement|null>(null);
  const [loaded,setLoaded] = useState<ImportSession|null>(null);
  const [error,setError] = useState(false);
  useEffect(() => {
    if (!anchor) return;
    let current = true;
    setLoaded(null); setError(false);
    api.getImportSession(session.id).then(result => {if(current) setLoaded(result);}).catch(() => {if(current) setError(true);});
    return () => {current=false;};
  }, [anchor,session]);
  const categories = importHintCategories(loaded?.preview?.warnings ?? []);
  return <>
    <button type="button" aria-label={`Hinweise und Handlungsbedarf für IS-${session.id}`} aria-haspopup="dialog" aria-expanded={Boolean(anchor)} onClick={event=>setAnchor(event.currentTarget)} className={`absolute top-2 rounded px-1 text-[var(--ops-info)] focus-visible:outline focus-visible:outline-2 ${besideClose ? 'right-9' : 'right-2'}`} title="Hinweise, offene Entscheidungen und Fehler erklären">ⓘ</button>
    <Popover open={Boolean(anchor)} anchorEl={anchor} onClose={()=>setAnchor(null)} anchorOrigin={{vertical:'bottom',horizontal:'right'}} transformOrigin={{vertical:'top',horizontal:'right'}}>
      <div role="dialog" aria-label="Hinweise und Handlungsbedarf" className="w-80 max-w-[calc(100vw-32px)] space-y-3 p-4 text-sm">
        <strong>Hinweise und Handlungsbedarf</strong>
        <p>Hinweise sind Meldungen aus der Vorschau. Sie sind keine blockierenden Fehler; offene Entscheidungen werden separat gezählt.</p>
        {!loaded ? <p>{error ? 'Details konnten nicht geladen werden. Bitte erneut öffnen.' : 'Details werden geladen …'}</p> : <>
          <div><strong>{loaded.warnings} Hinweise</strong><ul className="mt-1 space-y-1">{categories.map(category=><li key={category.code}>{category.count} × {category.label}</li>)}</ul>{!categories.length && <p>Keine Hinweise.</p>}</div>
          <p><strong>{loaded.approvals.filter(a=>a.decision==='PENDING').length} offene Entscheidungen</strong><br/>Erfordern eine fachliche Klärung vor der Freigabe.</p>
          <p><strong>{loaded.errors} blockierende Fehler</strong><br/>Müssen vor dem Import korrigiert werden.</p>
        </>}
        <p className="text-xs text-[var(--ops-text-muted)]">Officials über Basis sind informativ und erzeugen allein keinen Handlungsbedarf.</p>
      </div>
    </Popover>
  </>;
}
