import { describe, expect, test } from 'vitest';
import { slot } from './downstream';

describe('slot', () => {
  test('a value passes through', () => {
    expect(slot({ a: 1 }, null)).toEqual({ value: { a: 1 }, error: null });
  });

  test('a failed request wins over any stale value', () => {
    expect(slot({ a: 1 }, new Error('API error: 502'))).toEqual({ value: null, error: 'API error: 502' });
  });

  test('a downstream error slot becomes the error', () => {
    expect(slot({ error: 'connection refused', url: 'http://risk' }, null)).toEqual({
      value: null,
      error: 'connection refused',
    });
  });

  test('nothing loaded yet is neither value nor error', () => {
    expect(slot(undefined, null)).toEqual({ value: null, error: null });
  });
});
