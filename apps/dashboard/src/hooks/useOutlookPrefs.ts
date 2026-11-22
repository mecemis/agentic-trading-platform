import { useCallback, useState } from 'react';
import { readOutlookPrefs, writeOutlookPrefs, type OutlookPrefs } from '@/lib/outlookPrefs';

/** Outlook preferences backed by localStorage (Settings ⇄ Markets page). */
export function useOutlookPrefs(): {
  readonly prefs: OutlookPrefs;
  readonly setPrefs: (next: OutlookPrefs) => void;
} {
  const [prefs, setState] = useState<OutlookPrefs>(() => readOutlookPrefs());
  const setPrefs = useCallback((next: OutlookPrefs) => {
    writeOutlookPrefs(next);
    setState(next);
  }, []);
  return { prefs, setPrefs };
}
