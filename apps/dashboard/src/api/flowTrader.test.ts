import { afterEach, describe, expect, test, vi } from 'vitest';
import { flowTraderApi } from './flowTrader';

afterEach(() => vi.unstubAllGlobals());

describe('flowTraderApi', () => {
  test.each(['status', 'events', 'trades'] as const)('reads %s without control credentials', async resource => {
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ items: [] })));
    vi.stubGlobal('fetch', fetch);
    await flowTraderApi[resource]();
    expect(fetch).toHaveBeenCalledWith(`/api/v1/flow-trader/${resource}`, { method: 'GET', headers: undefined });
  });

  test.each(['start', 'pause', 'flatten'] as const)('sends only a fixed action header for %s', async action => {
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ environment: 'testnet', real_money: false })));
    vi.stubGlobal('fetch', fetch);
    await flowTraderApi.control(action);
    expect(fetch).toHaveBeenCalledWith(`/api/v1/flow-trader/${action}`, { method: 'POST', headers: { 'X-Flow-Action': 'testnet-control' } });
  });

  test('preserves a structured gateway refusal', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: 'Operator token required' }), { status: 401 })));
    await expect(flowTraderApi.control('start')).rejects.toThrow('Operator token required');
  });

  test('preserves an HTTP error when a proxy returns non-JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('Bad Gateway', { status: 502, statusText: 'Bad Gateway' })));
    await expect(flowTraderApi.status()).rejects.toThrow('502 Bad Gateway');
  });
});
