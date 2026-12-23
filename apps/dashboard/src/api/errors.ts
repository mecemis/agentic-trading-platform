// The error every gateway call throws, with the response's status and detail
// kept, so a component can show a structured refusal instead of its text.
// A module of its own: tests mock '@/api/client', and this must stay real.

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly detail: unknown,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

/** One gate a run failed, as promotion-svc reports it. */
export interface FailedGate {
  readonly gate: string;
  readonly criteria: Readonly<Record<string, unknown>>;
  readonly actual: Readonly<Record<string, unknown>>;
  readonly reason: string | null;
}

function isFailedGate(value: unknown): value is FailedGate {
  if (!value || typeof value !== 'object') return false;
  const v = value as Record<string, unknown>;
  return typeof v.gate === 'string' && typeof v.criteria === 'object' && typeof v.actual === 'object';
}

/** The failed gates in a promotion refusal; null when the error carries none. */
export function failedGates(error: unknown): readonly FailedGate[] | null {
  if (!(error instanceof ApiError) || !error.detail || typeof error.detail !== 'object') return null;
  const gates = (error.detail as { gates?: unknown }).gates;
  if (!Array.isArray(gates)) return null;
  const valid = gates.filter(isFailedGate);
  return valid.length > 0 ? valid : null;
}
