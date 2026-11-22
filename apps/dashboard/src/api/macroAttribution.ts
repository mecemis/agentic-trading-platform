// Macro-attribution API client — proxied by the api-gateway.

import type { MacroAttributionResponse } from '@/types/macroAttribution';

export const macroAttributionApi = {
  explain: async (symbol: string, sessions = 5): Promise<MacroAttributionResponse> => {
    const res = await fetch(
      `/api/v1/macro-attribution/${encodeURIComponent(symbol)}?sessions=${sessions}`,
    );
    if (!res.ok) {
      // 404 is the normal cold state (no betas computed yet) and its body says
      // so, so the reason is surfaced rather than flattened into a generic
      // failure the operator cannot act on.
      throw new Error(`macro attribution failed: ${res.status} ${await res.text()}`);
    }
    return res.json() as Promise<MacroAttributionResponse>;
  },
};
