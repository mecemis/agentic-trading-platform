import { useTranslation } from 'react-i18next';
import type { EquitySector } from '@/types/equitySectors';
import { BreadthCell, RelativeCell, TrendCell, scoreTone, windowValue } from './cells';

interface Props {
  readonly sectors: readonly EquitySector[];
  readonly selected: string | null;
  readonly onSelect: (key: string) => void;
}

/**
 * The rotation board: sectors and themes ranked by measured relative strength.
 *
 * Themes are marked rather than separated. They belong in the same ranking —
 * "which slice of the market is gaining" is the same question for both — but a
 * theme is not a partition, so its row carries no breadth and says why.
 */
export function SectorBoardTable({ sectors, selected, onSelect }: Props) {
  const { t } = useTranslation('equity');
  return (
    <table className="data-table eq-board">
      <thead>
        <tr>
          <th>{t('board.sector')}</th>
          <th title={t('board.relativeHint')}>{t('board.rel1m')}</th>
          <th title={t('board.relativeHint')}>{t('board.rel3m')}</th>
          <th title={t('board.relativeHint')}>{t('board.rel6m')}</th>
          <th title={t('board.accelerationHint')}>{t('board.acceleration')}</th>
          <th title={t('board.breadthColumnHint')}>{t('board.breadth')}</th>
          <th title={t('board.dispersionHint')}>{t('board.dispersion')}</th>
          <th>{t('board.trendColumn')}</th>
          <th title={t('board.scoreHint')}>{t('board.score')}</th>
        </tr>
      </thead>
      <tbody>
        {sectors.map((sector) => (
          <tr
            key={sector.key}
            onClick={() => onSelect(sector.key)}
            className={selected === sector.key ? 'is-selected' : ''}
          >
            <td className="eq-board__name">
              <strong>{sector.label}</strong>{' '}
              <span className="text-muted eq-board__etf">{sector.etf}</span>
              {sector.is_theme && (
                <span className="eq-theme-tag" title={t('board.themeHint')}>
                  {t('board.theme')}
                </span>
              )}
            </td>
            <td>
              <RelativeCell value={windowValue(sector.relative, '1m')} />
            </td>
            <td>
              <RelativeCell value={windowValue(sector.relative, '3m')} />
            </td>
            <td>
              <RelativeCell value={windowValue(sector.relative, '6m')} />
            </td>
            <td>
              <RelativeCell value={sector.acceleration} />
            </td>
            <td>
              <BreadthCell sector={sector} />
            </td>
            <td className="text-muted">
              {sector.dispersion === null ? '—' : `${sector.dispersion.toFixed(1)}pp`}
            </td>
            <td>
              <TrendCell fast={sector.above_fast_ma} slow={sector.above_slow_ma} />
            </td>
            <td>
              <span style={{ color: scoreTone(sector.score) }}>{sector.score.toFixed(3)}</span>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
