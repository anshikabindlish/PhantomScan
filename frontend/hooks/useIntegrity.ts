'use client';

import { useCallback, useEffect, useState } from 'react';
import { getIntegrity, IntegrityReport } from '../lib/api';

interface UseIntegrityState {
  report: IntegrityReport | null;
  loading: boolean;
  error: Error | null;
}

interface UseIntegrityResult extends UseIntegrityState {
  retry: () => void;
}

export function useIntegrity(id: string): UseIntegrityResult {
  const [state, setState] = useState<UseIntegrityState>({
    report: null,
    loading: true,
    error: null,
  });

  const load = useCallback(async () => {
    setState((s) => ({ ...s, loading: true, error: null }));
    try {
      const report = await getIntegrity(id);
      setState({ report, loading: false, error: null });
    } catch (e) {
      setState({ report: null, loading: false, error: e as Error });
    }
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  return { ...state, retry: load };
}
