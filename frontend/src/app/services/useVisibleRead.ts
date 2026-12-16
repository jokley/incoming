import { useEffect, useRef, useState } from 'react';

/** Local view state. Event changes remount the workspace and discard these reads. */
export function useVisibleRead<T>(read: () => Promise<T>, enabled: boolean, pollMs?: number) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState(false);
  const [updatedAt, setUpdatedAt] = useState<number>();
  const lastRead = useRef(-Infinity);
  const lastStarted = useRef(-Infinity);
  const pending = useRef(false);
  const mounted = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    if (!enabled) return;
    const refresh = async () => {
      const now = performance.now();
      if (document.visibilityState === 'hidden' || pending.current || now - lastStarted.current < 750) return;
      pending.current = true;
      lastStarted.current = now;
      try {
        const result = await read();
        if (mounted.current) {
          lastRead.current = performance.now();
          setData(result);
          setUpdatedAt(Date.now());
          setError(false);
        }
      } catch {
        if (mounted.current) setError(true);
      } finally {
        pending.current = false;
      }
    };
    const wake = () => { void refresh(); };
    if (performance.now() - lastRead.current >= (pollMs ?? 30_000)) wake();
    const interval = pollMs === undefined ? undefined : window.setInterval(wake, pollMs);
    window.addEventListener('focus', wake);
    document.addEventListener('visibilitychange', wake);
    return () => {
      window.clearInterval(interval);
      window.removeEventListener('focus', wake);
      document.removeEventListener('visibilitychange', wake);
    };
  }, [enabled, pollMs, read]);

  return { data, error: enabled && error, updatedAt };
}
