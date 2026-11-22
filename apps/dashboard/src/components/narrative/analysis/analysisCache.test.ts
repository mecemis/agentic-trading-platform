import { beforeEach, describe, expect, test } from 'vitest';
import { clearAnalysisCache, countAnalysisCache, readAnalysisCache, writeAnalysisCache } from './analysisCache';

describe('analysisCache', () => {
  beforeEach(() => localStorage.clear());

  test('writes and reads back a keyed entry with a timestamp', () => {
    const key = ['narrative-analysis', 'flows', null];
    writeAnalysisCache(key, { posture: 'risk_on' });

    const entry = readAnalysisCache<{ posture: string }>(key);
    expect(entry?.data.posture).toBe('risk_on');
    expect(typeof entry?.at).toBe('number');
  });

  test('read returns undefined for a missing key', () => {
    expect(readAnalysisCache(['narrative-analysis', 'nope'])).toBeUndefined();
  });

  test('count and clear only touch analysis-cache entries', () => {
    localStorage.setItem('unrelated-key', 'keep-me');
    writeAnalysisCache(['narrative-analysis', 'a'], { v: 1 });
    writeAnalysisCache(['narrative-analysis', 'b'], { v: 2 });
    expect(countAnalysisCache()).toBe(2);

    const removed = clearAnalysisCache();
    expect(removed).toBe(2);
    expect(countAnalysisCache()).toBe(0);
    expect(localStorage.getItem('unrelated-key')).toBe('keep-me'); // untouched
  });
});
