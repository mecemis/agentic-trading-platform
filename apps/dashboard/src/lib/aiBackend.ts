// Display names for AI backend keys. The wire value stays the registry key
// ('cli', 'openai', …) — persisted in research.control and analysis rows —
// only what the operator sees changes.

const AI_BACKEND_LABELS: Record<string, string> = {
  cli: 'claude',
};

export function formatAiBackend(backend: string): string {
  return AI_BACKEND_LABELS[backend] ?? backend;
}
