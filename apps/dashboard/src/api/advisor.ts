// The platform advisor, proxied by the api-gateway to advisor-agent
// (`/api/v1/advisor/*`). Read-only: it answers and reads status, never acts.

import type { AdvisorResponse, AskBody, ReplyBody } from '@/types/advisor';

const BASE = '/api/v1/advisor';

async function post(path: string, body: AskBody | ReplyBody): Promise<AdvisorResponse> {
  const res = await fetch(`${BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const payload: unknown = await res.json();
      if (payload && typeof payload === 'object' && 'detail' in payload) {
        const value = (payload as { detail: unknown }).detail;
        detail = typeof value === 'string' ? value : JSON.stringify(value);
      }
    } catch {
      // non-JSON error body: keep the status line
    }
    throw new Error(detail);
  }
  return res.json() as Promise<AdvisorResponse>;
}

export const advisorApi = {
  ask: (body: AskBody) => post('/ask', body),
  reply: (body: ReplyBody) => post('/reply', body),
};
