import { useEffect, useMemo, useState } from 'react';
import { Dialog, DialogContent } from '@mui/material';
import { History, Loader2 } from 'lucide-react';
import { useNavigate } from 'react-router';
import { DialogFooter, DialogHeader, InfoPanel, OpsButton } from '../../design-system';
import { api } from '../../services/api';
import { describeAuditEvent, type AuditActivityContext } from '../../services/auditActivity';
import { ActivityTimeline } from './ActivityTimeline';
import { useAuditPages } from './activityData';

export function ActivityHistoryDialog({ entityType, entityId, onClose }: { entityType: string | null; entityId: string | null; onClose: () => void }) {
  const navigate = useNavigate();
  const [context, setContext] = useState<AuditActivityContext>({});
  const { events, loading, error, hasMore, loadMore, retryPage } = useAuditPages(
    entityType ?? undefined, entityId ?? undefined, Boolean(entityType && entityId));
  useEffect(() => {
    if (!entityType || !entityId) return;
    let active = true;
    Promise.all([api.getAthleteDirectory().catch(() => []), api.getHotels().catch(() => []), api.getRoomTypes().catch(() => []), api.getEvents().catch(() => []), api.getImportSessions().catch(() => [])])
      .then(([athletes, hotels, roomTypes, eventItems, importSessions]) => {
        if (active) setContext({ athletes, hotels, roomTypes, events: eventItems, importSessions });
      });
    return () => { active = false; };
  }, [entityId, entityType]);
  const items = useMemo(() => events.map(event => ({ event, description: describeAuditEvent(event, context) })), [context, events]);
  return <Dialog open={Boolean(entityType && entityId)} onClose={onClose} fullWidth maxWidth="md">
    <div className="bg-[var(--ops-surface)] text-[var(--ops-text)]"><DialogHeader title="Änderungsverlauf" subtitle="Vollständige fachliche Historie · schreibgeschützt" />
      <DialogContent dividers><div className="mb-5 flex items-center gap-2 text-sm text-[var(--ops-text-muted)]"><History size={17}/>Alle Änderungen an diesem Objekt in zeitlicher Reihenfolge.</div>
        {error && <InfoPanel tone="error" title="Laden fehlgeschlagen">Der Änderungsverlauf konnte nicht geladen werden.</InfoPanel>}
        {loading && !items.length ? <div className="flex justify-center gap-2 py-14 text-sm text-[var(--ops-text-muted)]"><Loader2 className="animate-spin" size={20}/>Aktivitäten werden geladen …</div> : (items.length > 0 || !error) && <ActivityTimeline items={items} onOpen={item => { if (item.description.href) { onClose(); navigate(item.description.href); } }}/>}
        {error && <OpsButton onClick={retryPage}>Erneut laden</OpsButton>}{hasMore && !error && <OpsButton onClick={loadMore} disabled={loading}>Weitere Änderungen laden</OpsButton>}
      </DialogContent><DialogFooter><OpsButton onClick={onClose}>Schließen</OpsButton></DialogFooter></div>
  </Dialog>;
}
