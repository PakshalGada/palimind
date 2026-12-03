import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../../api';
import type { DocumentDiagnostics, DocumentIndexRun, DocumentStats } from '../../types';
import type { KnowledgeSurfaceScope } from '../../lib/knowledgeScope';

const ACTIVE = new Set(['queued', 'running', 'starting', 'paused']);

/**
 * Index status for one knowledge scope.
 *
 * Keeps the stats, diagnostics and the latest sync run together so the header
 * and Files panel never disagree about what is happening. Polling stops as soon
 * as the run reaches a terminal status.
 */
export function useDocumentIndex(scope: KnowledgeSurfaceScope | null) {
  const apiScope = scope?.scope ?? '';
  // Spaces all share `scope=field`, so the identity must include the space id
  // or switching spaces while Files is mounted would keep the old stats.
  const scopeKey = scope
    ? `${scope.kind}:${scope.spaceId ?? scope.scope}:${scope.root}`
    : '';
  const [stats, setStats] = useState<DocumentStats | null>(null);
  const [diagnostics, setDiagnostics] = useState<DocumentDiagnostics | null>(null);
  const [run, setRun] = useState<DocumentIndexRun | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const requestSeq = useRef(0);

  const refresh = useCallback(async () => {
    if (!scopeKey) {
      setStats(null);
      setDiagnostics(null);
      return;
    }
    const seq = ++requestSeq.current;
    setLoading(true);
    try {
      const [statsData, diagnosticData] = await Promise.all([
        api.document.stats(apiScope),
        api.document.diagnostics(apiScope),
      ]);
      if (seq !== requestSeq.current) return;
      if (statsData.error) {
        setError(statsData.error);
      } else {
        setStats(statsData);
        setError(null);
        if (statsData.last_run) {
          setRun(statsData.last_run);
          if (ACTIVE.has(String(statsData.last_run.status))) setSyncing(true);
        }
      }
      if (!diagnosticData.error) setDiagnostics(diagnosticData);
    } catch (err) {
      if (seq === requestSeq.current) {
        setError(err instanceof Error ? err.message : 'Could not read the index.');
      }
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }, [scopeKey, apiScope]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    const handler = () => void refresh();
    window.addEventListener('palimind:sources-changed', handler);
    window.addEventListener('palimind:spaces-changed', handler);
    return () => {
      window.removeEventListener('palimind:sources-changed', handler);
      window.removeEventListener('palimind:spaces-changed', handler);
    };
  }, [refresh]);

  // Poll the active run. The first poll is scheduled immediately after sync.
  useEffect(() => {
    if (!run || !ACTIVE.has(String(run.status))) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void (async () => {
        try {
          const data = await api.document.run(run.run_id);
          if (cancelled) return;
          if (data.run) {
            setRun(data.run);
            if (!ACTIVE.has(String(data.run.status))) {
              setSyncing(false);
              window.dispatchEvent(new CustomEvent('palimind:sources-changed'));
              void refresh();
            }
          }
        } catch {
          if (!cancelled) setSyncing(false);
        }
      })();
    }, 1100);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [run, refresh]);

  const sync = useCallback(async () => {
    if (!apiScope) return { run: null, error: 'No knowledge scope selected.' };
    setSyncing(true);
    setError(null);
    try {
      const data = await api.document.sync(apiScope);
      if (data.error) {
        setError(data.error);
        setSyncing(false);
        return { run: null, error: data.error };
      }
      if (data.run) {
        setRun(data.run);
        if (!ACTIVE.has(String(data.run.status))) {
          setSyncing(false);
          void refresh();
        }
      } else {
        setSyncing(false);
        void refresh();
      }
      return { run: data.run ?? null, error: null };
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Sync failed.';
      setError(message);
      setSyncing(false);
      return { run: null, error: message };
    }
  }, [apiScope, refresh]);

  const cancel = useCallback(async () => {
    if (!run) return;
    const data = await api.document.cancelRun(run.run_id);
    if (data.run) setRun(data.run);
    if (data.run && !ACTIVE.has(String(data.run.status))) setSyncing(false);
  }, [run]);

  const resume = useCallback(async () => {
    if (!run) return;
    setSyncing(true);
    const data = await api.document.resumeRun(run.run_id);
    if (data.run) setRun(data.run);
    else setSyncing(false);
  }, [run]);

  return {
    stats,
    diagnostics,
    run,
    loading,
    syncing,
    error,
    refresh,
    sync,
    cancel,
    resume,
  };
}
