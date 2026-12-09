// The gateway attributes admin actions to its configured operator, so the
// dashboard must not claim a name of its own in the request.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { api } from './client';

function lastCall(fetchMock: ReturnType<typeof vi.fn>): [string, RequestInit | undefined] {
  return fetchMock.mock.calls[fetchMock.mock.calls.length - 1] as [string, RequestInit | undefined];
}

describe('api operator attribution', () => {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify({ name: 'alice' }), { status: 200 }));

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    fetchMock.mockClear();
  });

  it('activating the kill switch sends only the reason and environment', async () => {
    await api.activateKillSwitch('exchange outage', 'paper');

    const [url, init] = lastCall(fetchMock);
    expect(url).toBe('/api/v1/admin/kill-switch');
    expect(JSON.parse(String(init?.body))).toEqual({ reason: 'exchange outage', environment: 'paper' });
  });

  it('reads the operator the gateway acts for', async () => {
    await expect(api.getOperator()).resolves.toEqual({ name: 'alice' });
    expect(lastCall(fetchMock)[0]).toBe('/api/v1/admin/operator');
  });
});
