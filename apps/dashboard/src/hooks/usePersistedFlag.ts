import { useCallback, useState } from 'react';

/**
 * A boolean the operator toggles, remembered across reloads.
 *
 * Layout preferences are presentation state, not server state — same reasoning
 * as `outlookPrefs`. Reads are lazy (once, on mount) so a disabled/full
 * localStorage degrades to the default instead of throwing during render.
 */
export function usePersistedFlag(key: string, defaultValue: boolean): readonly [boolean, (next: boolean) => void] {
  const [value, setValue] = useState<boolean>(() => {
    try {
      const raw = localStorage.getItem(key);
      return raw == null ? defaultValue : raw === 'true';
    } catch {
      return defaultValue;
    }
  });

  const update = useCallback(
    (next: boolean) => {
      setValue(next);
      try {
        localStorage.setItem(key, String(next));
      } catch {
        // quota / private mode — non-fatal, the default applies next load
      }
    },
    [key],
  );

  return [value, update] as const;
}
