import { useTranslation } from 'react-i18next';
import { failedGates, type FailedGate } from '@/api/errors';

const DECIMALS = 2;

function fmt(value: unknown): string | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null;
  return Number.isInteger(value) ? String(value) : value.toFixed(DECIMALS);
}

function first(values: Readonly<Record<string, unknown>>): unknown {
  return Object.values(values)[0];
}

function GateLine({ gate }: { readonly gate: FailedGate }) {
  const { t } = useTranslation('strategy');
  const name = t(`gates.name.${gate.gate}`, { defaultValue: gate.gate });
  const need = fmt(first(gate.criteria));
  const have = fmt(first(gate.actual)) ?? t('gates.notComputable');
  if (need === null) return <li>{t('gates.other', { name, reason: gate.reason ?? gate.gate })}</li>;
  const template = gate.gate.startsWith('max_') ? 'gates.atMost' : 'gates.atLeast';
  return <li>{t(template, { name, need, have })}</li>;
}

/** Why a promotion step was refused: each failed gate, or the error's text when it lists none. */
export function GateFailures({ error }: { readonly error: Error }) {
  const { t } = useTranslation('strategy');
  const gates = failedGates(error);
  if (gates === null) {
    return (
      <p className="text-xs new-strategy__problems" role="alert">
        {error.message}
      </p>
    );
  }
  return (
    <div className="text-xs new-strategy__problems" role="alert">
      <p>{t('gates.refused')}</p>
      <ul className="promotion__failures">
        {gates.map((g) => (
          <GateLine key={g.gate} gate={g} />
        ))}
      </ul>
    </div>
  );
}
