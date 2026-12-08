// Reading one part of an aggregated gateway response, which may have failed on its own.
import { isDownstreamError, type DownstreamError } from '@/types/overview';

export interface Slot<T> {
  readonly value: T | null;
  /** Why the value is missing: the request failed or the part errored. */
  readonly error: string | null;
}

export function slot<T extends object>(value: T | DownstreamError | undefined, requestError: Error | null): Slot<T> {
  if (requestError !== null) return { value: null, error: requestError.message };
  if (value === undefined) return { value: null, error: null };
  if (isDownstreamError(value)) return { value: null, error: value.error };
  return { value, error: null };
}
