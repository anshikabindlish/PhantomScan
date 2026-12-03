'use client';

import { useCallback, useEffect, useState } from 'react';
import { listScans, Scan } from '../lib/api';

interface UseScansState {
  scans: Scan[] | null;
  loading: boolean;
  error: Error | null;
}

interface UseScansResult extends UseScansState {
  retry: () => void;
}

export function useScans(): UseScansResult {
  const [state, setState] = useState<UseScansState>({
    scans: null,
    loading: true,
    error: null,
  });

  const load = useCallback(async () => {
    setState((s) => ({ ...s, loading: true, error: null }));
    try {
      const scans = await listScans();
      setState({ scans, loading: false, error: null });
    } catch (e) {
      setState({ scans: null, loading: false, error: e as Error });
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return { ...state, retry: load };
}
