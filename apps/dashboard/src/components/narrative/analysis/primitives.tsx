import type { FlowPosture, NarrativeStage, PortfolioVerdict, TokenVerdict } from '@/types/narrative';
import { useTranslation } from 'react-i18next';
import { StatusBadge } from '@/components/ui';

// Advisory lean → StatusBadge status. A lean is a quality read, never a trade signal.
const VERDICT_STATUS: Record<TokenVerdict, string> = {
  constructive: 'approved',
  neutral: 'muted',
  cautious: 'warning',
  avoid: 'rejected',
};

const STAGE_STATUS: Record<NarrativeStage, string> = {
  emerging: 'approved',
  accelerating: 'active',
  mature: 'muted',
  fading: 'rejected',
};

const POSTURE_STATUS: Record<FlowPosture, string> = {
  risk_on: 'approved',
  balanced: 'muted',
  risk_off: 'rejected',
  mixed: 'warning',
};

const PORTFOLIO_VERDICT_STATUS: Record<PortfolioVerdict, string> = {
  sound: 'approved',
  balanced: 'muted',
  concentrated: 'warning',
  aggressive: 'rejected',
};

export function VerdictBadge({ verdict }: { readonly verdict: TokenVerdict }) {
  return <StatusBadge status={VERDICT_STATUS[verdict] ?? 'unknown'} label={verdict} size="sm" />;
}

export function StageBadge({ stage }: { readonly stage: NarrativeStage }) {
  return <StatusBadge status={STAGE_STATUS[stage] ?? 'unknown'} label={stage} size="sm" />;
}

export function PostureBadge({ posture }: { readonly posture: FlowPosture }) {
  return <StatusBadge status={POSTURE_STATUS[posture] ?? 'unknown'} label={posture.replaceAll('_', '-')} size="sm" />;
}

export function PortfolioVerdictBadge({ verdict }: { readonly verdict: PortfolioVerdict }) {
  return <StatusBadge status={PORTFOLIO_VERDICT_STATUS[verdict] ?? 'unknown'} label={verdict} size="sm" />;
}

export function Bullets({
  title,
  items,
  tone,
}: {
  readonly title: string;
  readonly items: ReadonlyArray<string>;
  readonly tone: 'up' | 'down';
}) {
  if (items.length === 0) return null;
  return (
    <div className="nrv-an__col">
      <h4 className={`nrv-an__h ${tone === 'up' ? 'text-green' : 'text-red'}`}>{title}</h4>
      <ul className="nrv-an__list">
        {items.map((it, i) => (
          <li key={i}>{it}</li>
        ))}
      </ul>
    </div>
  );
}

export function Chips({ label, items }: { readonly label: string; readonly items: ReadonlyArray<string> }) {
  if (items.length === 0) return null;
  return (
    <div className="nrv-an__chips">
      <span className="nrv-an__chips-label">{label}</span>
      {items.map((it) => (
        <span key={it} className="nrv-an__chip">
          {it.replaceAll('_', ' ')}
        </span>
      ))}
    </div>
  );
}

export function Confidence({ value }: { readonly value: number }) {
  const { t } = useTranslation();
  return <span className="nrv-an__conf">{t('aiShell.confidence', { pct: (value * 100).toFixed(0) })}</span>;
}
