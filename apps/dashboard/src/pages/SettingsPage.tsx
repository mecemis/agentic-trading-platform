import { useTranslation } from 'react-i18next';
import { SectionHeader } from '@/components/ui';
import { AiAnalysisCard } from '@/components/settings/AiAnalysisCard';
import { AiTasksCard } from '@/components/settings/AiTasksCard';
import { AnalysisCacheCard } from '@/components/settings/AnalysisCacheCard';
import { LlmSourcesCard } from '@/components/settings/LlmSourcesCard';
import { OutlookSettingsCard } from '@/components/settings/OutlookSettingsCard';
import { PlatformStatusCard } from '@/components/settings/PlatformStatusCard';
import { TradingGuardsCard } from '@/components/settings/TradingGuardsCard';
import { PromotionGatesCard } from '@/components/settings/PromotionGatesCard';

/**
 * Runtime-switchable system parameters, all through audited service paths:
 * AI analysis source/model, operator-added AI sources, risk-engine trading
 * guards, platform health. Nothing here edits env files or restarts services.
 */
export function SettingsPage() {
  const { t } = useTranslation('settings');
  return (
    <div className="settings-page">
      <SectionHeader title={t('page.title')} subtitle={t('page.subtitle')} />
      <div className="settings-page__grid">
        <AiAnalysisCard />
        <AiTasksCard />
        <LlmSourcesCard />
        <OutlookSettingsCard />
        <AnalysisCacheCard />
        <TradingGuardsCard />
        <PromotionGatesCard />
        <PlatformStatusCard />
      </div>
    </div>
  );
}
