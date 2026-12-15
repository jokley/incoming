import { useEffect, useState } from 'react';
import { ArrowRight, History } from 'lucide-react';
import { api } from '../../services/api';
import type { AuditEvent } from '../../types';
import { ActivityHistoryDialog } from './ActivityHistoryDialog';

const dateTime = (value?: string) => value ? new Date(value).toLocaleString('de-DE', { dateStyle: 'medium', timeStyle: 'short' }) : '—';

export function ActivitySummaryCard({ entityType, entityId, createdAt, updatedAt }: { entityType: string; entityId?: string | null; createdAt?: string | null; updatedAt?: string | null }) {
  const [historyOpen, setHistoryOpen] = useState(false);
  const [latest, setLatest] = useState<{ key: string; event?: AuditEvent }>();
  const key = JSON.stringify([entityType, entityId]);
  useEffect(() => {
    if (!entityId) return;
    const controller = new AbortController();
    void api.getAuditEvents(1, { objectType: entityType, objectId: entityId, perPage: 1, latestOnly: true, signal: controller.signal })
      .then(({ items }) => { if (!controller.signal.aborted) setLatest({ key, event: items[0] }); })
      .catch(() => { if (!controller.signal.aborted) setLatest({ key }); });
    return () => controller.abort();
  }, [key, entityId, entityType]);
  const event = latest?.key === key ? latest.event : undefined;
  const metadata = { createdAt, updatedAt: event?.createdAt || updatedAt,
    updatedBy: event ? event.displayName || event.username || 'System' : undefined };
  if (!entityId && !Object.values(metadata).some(Boolean)) return null;
  return <><section className="overflow-hidden rounded-xl border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)]">
    <div className="flex items-center gap-2 border-b border-[var(--ops-divider)] px-4 py-3"><History size={18} className="text-[var(--ops-text-muted)]"/><div><h3 className="font-extrabold">Aktivität</h3><p className="text-xs text-[var(--ops-text-muted)]">Systeminformationen zur Nachvollziehbarkeit</p></div></div>
    <dl className="grid gap-4 p-4 text-sm sm:grid-cols-2">{metadata.createdAt && <Fact label="Erstellt am" value={dateTime(metadata.createdAt)}/>} {metadata.updatedAt && <Fact label="Zuletzt geändert am" value={dateTime(metadata.updatedAt)}/>} {metadata.updatedBy && <Fact label="Zuletzt geändert von" value={metadata.updatedBy}/>}</dl>
    <button type="button" disabled={!entityId} onClick={() => setHistoryOpen(true)} className="flex w-full items-center justify-between border-t border-[var(--ops-divider)] px-4 py-3 text-sm font-bold text-[var(--ops-primary)] hover:bg-[var(--ops-surface-overlay)] disabled:opacity-50">Änderungsverlauf anzeigen <ArrowRight size={16}/></button>
  </section>{historyOpen && entityId && <ActivityHistoryDialog key={key} entityType={entityType} entityId={entityId} onClose={() => setHistoryOpen(false)}/>}</>;
}
/** @deprecated Use the product name ActivitySummaryCard. */
export const ActivityInfoBlock = ActivitySummaryCard;
function Fact({ label, value }: { label: string; value: string }) { return <div><dt className="text-xs font-bold text-[var(--ops-text-muted)]">{label}</dt><dd className="mt-1 font-semibold">{value}</dd></div>; }
