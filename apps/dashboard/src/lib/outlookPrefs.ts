// Operator preferences for the outlook feature (localStorage — presentation
// preferences, deliberately not server state): how the three signals fuse and
// how wide the news-synthesis window is.

export type FusionMode = 'deterministic' | 'llm';

export interface OutlookPrefs {
  readonly fusionMode: FusionMode;
  readonly synthesisWindowHours: number;
  readonly synthesisMaxArticles: number;
}

export const DEFAULT_OUTLOOK_PREFS: OutlookPrefs = {
  fusionMode: 'deterministic',
  synthesisWindowHours: 48,
  synthesisMaxArticles: 15,
};

// Mirror the server-side SynthesizeRequest bounds so a saved pref can never
// produce a 422.
export const SYNTHESIS_WINDOW_BOUNDS = { min: 1, max: 168 } as const;
export const SYNTHESIS_ARTICLES_BOUNDS = { min: 3, max: 25 } as const;

const STORAGE_KEY = 'outlook-prefs';

function clamp(value: unknown, min: number, max: number, fallback: number): number {
  const n = typeof value === 'number' && Number.isFinite(value) ? Math.round(value) : fallback;
  return Math.min(max, Math.max(min, n));
}

export function readOutlookPrefs(): OutlookPrefs {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw == null) return DEFAULT_OUTLOOK_PREFS;
    const parsed = JSON.parse(raw) as Partial<OutlookPrefs>;
    return {
      fusionMode: parsed.fusionMode === 'llm' ? 'llm' : 'deterministic',
      synthesisWindowHours: clamp(
        parsed.synthesisWindowHours,
        SYNTHESIS_WINDOW_BOUNDS.min,
        SYNTHESIS_WINDOW_BOUNDS.max,
        DEFAULT_OUTLOOK_PREFS.synthesisWindowHours,
      ),
      synthesisMaxArticles: clamp(
        parsed.synthesisMaxArticles,
        SYNTHESIS_ARTICLES_BOUNDS.min,
        SYNTHESIS_ARTICLES_BOUNDS.max,
        DEFAULT_OUTLOOK_PREFS.synthesisMaxArticles,
      ),
    };
  } catch {
    return DEFAULT_OUTLOOK_PREFS;
  }
}

export function writeOutlookPrefs(prefs: OutlookPrefs): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    // quota / private mode — non-fatal, defaults apply next load
  }
}
