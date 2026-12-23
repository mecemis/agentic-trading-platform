import { describe, expect, test } from 'vitest';
import { NewsDisabledError, newsRetry } from './newsErrors';

describe('newsRetry', () => {
  test('a switched-off news feature is not retried: it will not come back on its own', () => {
    expect(newsRetry(undefined)(0, new NewsDisabledError())).toBe(false);
    expect(newsRetry(true)(0, new NewsDisabledError())).toBe(false);
  });

  test("other failures follow the client's own rule", () => {
    const failure = new Error('news API error: 502');
    expect(newsRetry(undefined)(0, failure)).toBe(true);
    expect(newsRetry(undefined)(3, failure)).toBe(false);
    expect(newsRetry(false)(0, failure)).toBe(false);
    expect(newsRetry(1)(1, failure)).toBe(false);
  });
});
