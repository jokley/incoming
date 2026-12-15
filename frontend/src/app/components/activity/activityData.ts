import { useEffect, useState } from 'react';
import { api } from '../../services/api';
import type { AuditEvent } from '../../types';

export function useAuditPages(objectType?: string, objectId?: string, enabled = true) {
  const scope = JSON.stringify([objectType, objectId, enabled]);
  const [request, setRequest] = useState({ scope, page: 1 });
  const [data, setData] = useState<{ scope: string; page: number; pages: number; events: AuditEvent[] }>({
    scope, page: 0, pages: 0, events: [],
  });
  const [retry, setRetry] = useState(0);
  const [failed, setFailed] = useState<typeof request>();
  const page = request.scope === scope ? request.page : 1;

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    void api.getAuditEvents(page, { perPage: 25, objectType, objectId, signal: controller.signal })
      .then(result => {
        if (controller.signal.aborted) return;
        setFailed(undefined);
        setData(previous => {
          const earlier = page > 1 && previous.scope === scope ? previous.events : [];
          const seen = new Set(earlier.map(event => event.id));
          return { scope, page, pages: result.pages, events: [...earlier, ...result.items.filter(event => !seen.has(event.id))] };
        });
      })
      .catch(() => { if (!controller.signal.aborted) setFailed({ scope, page }); });
    return () => controller.abort();
  }, [enabled, objectType, objectId, page, scope, retry]);

  const current = data.scope === scope ? data : undefined;
  const error = failed?.scope === scope && failed.page === page;
  const loading = enabled && !error && current?.page !== page;

  return {
    events: current?.events ?? [],
    loading,
    error,
    hasMore: Boolean(current && current.page < current.pages),
    retryPage: () => {
      setFailed(undefined);
      setRetry(current => current + 1);
    },
    loadMore: () => {
      if (!loading && !error && current && current.page < current.pages) {
        setRequest({ scope, page: current.page + 1 });
      }
    },
  };
}
