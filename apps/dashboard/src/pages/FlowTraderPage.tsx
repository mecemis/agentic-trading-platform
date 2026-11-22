import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { flowTraderApi } from '@/api/flowTrader';
import type { FlowAction, FlowPosition, FlowStatus, FlowTrade } from '@/api/flowTrader';
import { LoadingSpinner, MetricCard, SectionHeader } from '@/components/ui';
import './FlowTraderPage.css';

const STATE: Readonly<Record<string, string>> = {
  stopped: 'Durduruldu', running: 'Çalışıyor', paused: 'Yeni girişler durduruldu',
  halted: 'İşlem döngüsü durduruldu', error: 'Müdahale gerekiyor',
};
const money = (value: number | undefined) => value == null || !Number.isFinite(value)
  ? '—' : `${value.toLocaleString('tr-TR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USDT`;
const number = (value: number | undefined) => value == null || !Number.isFinite(value)
  ? '—' : value.toLocaleString('tr-TR', { maximumFractionDigits: 6 });
const percent = (value: number | undefined) => value == null ? '—' : `%${number(value * 100)}`;
const time = (value: string | undefined) => value && Number.isFinite(Date.parse(value))
  ? new Date(value).toLocaleString('tr-TR') : '—';
const textValue = (value: unknown): string | null => typeof value === 'string' ? value : null;
const numericValue = (value: unknown): number | undefined => typeof value === 'number' && Number.isFinite(value) ? value : undefined;
const record = (value: unknown): Readonly<Record<string, unknown>> => value && typeof value === 'object' && !Array.isArray(value) ? value as Readonly<Record<string, unknown>> : {};

function DataReadiness({ data }: { readonly data: FlowStatus }) {
  const modelReason = textValue(data.model?.reason);
  const modelMessages: Readonly<Record<string, string>> = {
    insufficient_closed_shadow_trades: 'AI doğrulama verisi bekleniyor. Yeterli kapanan simülasyon işlemi henüz yok.',
    insufficient_nonoverlapping_history: 'Birbirinden ayrılmış eğitim ve doğrulama dönemleri için veri birikiyor.',
    holdout_out_of_distribution: 'Doğrulama dönemindeki koşullar eğitim verisinden farklı; model etkin değil.',
    no_validated_net_advantage: 'Maliyet sonrası avantaj doğrulanamadı; model etkin değil.',
    chronological_screen_passed: 'Model zaman sıralı ön değerlendirmeyi geçti. Gelecek kârlılığı henüz kanıtlanmış değildir.',
  };
  const environments = record(data.feed?.environments);
  const markets = Object.entries(environments).flatMap(([environment, symbols]) => Object.entries(record(symbols)).map(([symbol, value]) => ({ environment, symbol, health: record(value) })));
  return <div className="card" style={{ padding: '16px 20px' }}>
    <SectionHeader title="Veri ve AI durumu" />
    <p>{textValue(data.feed?.message) ?? textValue(data.feed?.status) ?? (data.ready ? 'İşlem öncesi veri denetimleri hazır.' : 'Veri hazırlığı sürüyor; yeni girişler kapalı.')}</p>
    <p>{textValue(data.model?.message) ?? (modelReason ? modelMessages[modelReason] ?? modelReason : 'AI doğrulama verisi bekleniyor. Kanıtlanmış kârlılık veya güven oranı henüz yok.')}</p>
    {numericValue(data.model?.samples) !== undefined && <p>{number(numericValue(data.model?.samples))} / {number(numericValue(data.model?.min_samples))} kapanan simülasyon işlemi · Eğitim ve doğrulama sonuçları ayrı değerlendirilir.</p>}
    {!!markets.length && <div style={{ overflowX: 'auto' }}><table className="data-table" aria-label="Parite veri hazırlığı">
      <thead><tr>{['Ortam', 'Parite', 'Hazırlık', 'Emir defteri yaşı', 'Durum'].map(label => <th key={label}>{label}</th>)}</tr></thead>
      <tbody>{markets.map(({ environment, symbol, health }) => <tr key={`${environment}-${symbol}`}>
        <td>{environment === 'testnet' ? 'Testnet' : environment === 'shadow' ? 'Simülasyon' : environment}</td><td>{symbol}</td>
        <td>{health.ready === true ? 'Hazır' : 'Bekliyor'}</td><td>{number(numericValue(health.book_age_seconds))} sn</td><td>{textValue(health.reason) ?? '—'}</td>
      </tr>)}</tbody>
    </table></div>}
  </div>;
}

function Positions({ items }: { readonly items: readonly FlowPosition[] }) {
  if (!items.length) return <p className="text-muted">Açık testnet pozisyonu yok.</p>;
  return <div style={{ overflowX: 'auto' }}><table className="data-table" aria-label="Açık testnet pozisyonları">
    <thead><tr>{['Parite', 'Yön', 'Miktar', 'Giriş', 'Mark', 'Stop', 'Hedef', 'Açık kâr / zarar'].map(label => <th key={label}>{label}</th>)}</tr></thead>
    <tbody>{items.map(item => <tr key={`${item.environment}-${item.symbol}-${item.side}`}>
      <td>{item.symbol}</td><td>{item.side}</td><td>{number(item.quantity)}</td>
      <td>{number(item.entry)}</td><td>{number(item.mark)}</td><td>{number(item.stop)}</td><td>{number(item.target)}</td><td>{money(item.unrealized_pnl)}</td>
    </tr>)}</tbody>
  </table></div>;
}

function Trades({ items }: { readonly items: readonly FlowTrade[] }) {
  if (!items.length) return <p className="text-muted">Henüz kapanan işlem yok.</p>;
  return <div style={{ overflowX: 'auto' }}><table className="data-table" aria-label="Kapanan işlemler">
    <thead><tr>{['Kapanış', 'Ortam', 'Parite', 'Yön', 'Giriş → çıkış', 'Komisyon', 'Funding', 'Net kâr / zarar', 'Çıkış nedeni'].map(label => <th key={label}>{label}</th>)}</tr></thead>
    <tbody>{items.map(item => <tr key={item.id}>
      <td>{time(item.closed_at)}</td><td>{item.environment === 'testnet' ? 'Testnet' : item.environment === 'shadow' ? 'Simülasyon' : item.environment}</td><td>{item.symbol}</td><td>{item.side}</td>
      <td>{number(item.entry)} → {number(item.exit)}</td><td>{money(item.fees)}</td><td>{money(item.funding)}</td><td>{money(item.net_pnl)}</td><td>{item.reason}</td>
    </tr>)}</tbody>
  </table></div>;
}

export function FlowTraderPage() {
  const client = useQueryClient();
  const status = useQuery({ queryKey: ['flow-trader', 'status'], queryFn: flowTraderApi.status, refetchInterval: 5_000 });
  const events = useQuery({ queryKey: ['flow-trader', 'events'], queryFn: flowTraderApi.events, refetchInterval: 10_000 });
  const trades = useQuery({ queryKey: ['flow-trader', 'trades'], queryFn: flowTraderApi.trades, refetchInterval: 10_000 });
  const control = useMutation({
    mutationFn: (action: FlowAction) => flowTraderApi.control(action),
    onSuccess: data => { client.setQueryData(['flow-trader', 'status'], data); void client.invalidateQueries({ queryKey: ['flow-trader'] }); },
  });
  const data = status.data;
  const safe = data?.environment === 'testnet' && data.real_money === false;
  return <div className="page-grid flow-trader">
    <SectionHeader title="Akış Botu" subtitle="Order book, gerçekleşen işlemler ve squeeze verisiyle kısa vadeli işlem takibi." />
    <div className="card" style={{ padding: '16px 20px', borderLeft: '3px solid var(--color-amber, #d9a441)' }}>
      <strong>Binance Futures Testnet</strong>
      <p className="text-muted">Bu bot yalnız testnet emirleri gönderir. Gerçek para ile işlem etkinleştirme seçeneği yoktur.</p>
    </div>
    {status.isLoading && <LoadingSpinner />}
    {status.isError && <p role="alert">{status.error.message}</p>}
    {data && !safe && <p role="alert">Testnet yalıtımı doğrulanamadı; kontroller kapalı.</p>}
    {data && safe && <>
      <SectionHeader title={STATE[data.state] ?? data.state} subtitle={`Son güncelleme: ${time(data.updated_at)}`} actions={<>
        <button className="btn btn--primary" disabled={control.isPending || status.isError || !data.ready || !data.credentials_configured || data.state === 'running'} onClick={() => control.mutate('start')}>Testnet botunu başlat</button>
        <button className="btn" disabled={control.isPending || data.state === 'paused' || data.state === 'stopped'} onClick={() => control.mutate('pause')}>Yeni girişleri durdur</button>
        <button className="btn btn--danger" disabled={control.isPending} onClick={() => control.mutate('flatten')}>Tüm testnet pozisyonlarını kapat</button>
      </>} />
      <p className="text-muted">Yeni girişleri durdur: Açık pozisyonların stop ve çıkış yönetimi sürer. Tümünü kapat: Pozisyonları kapatır ve yeni girişleri durdurur.</p>
      {data.reason && <p role="status">{data.reason}</p>}
      {control.isError && <p role="alert">{control.error.message}</p>}
      <div className="metrics-grid">
        <MetricCard label="Bota ayrılan bütçe" value={money(data.capital)} />
        <MetricCard label="Testnet bot özsermayesi" value={money(data.equity)} />
        <MetricCard label="Günlük net kâr / zarar" value={money(data.daily_pnl)} variant={(data.daily_pnl ?? 0) < 0 ? 'danger' : 'default'} />
        <MetricCard label="Açık pozisyon" value={data.positions?.length ?? 0} />
      </div>
      <div className="card" style={{ padding: '16px 20px' }}>
        <SectionHeader title="Risk sınırları" />
        <p>İşlem riski: {percent(data.settings?.risk_fraction)} · Günlük erken durdurma: {percent(data.settings?.daily_stop_fraction)} · Mutlak durdurma: {percent(data.settings?.hard_stop_fraction)}</p>
        <p>En yüksek kaldıraç: {number(data.settings?.max_leverage)}x · En fazla {number(data.settings?.max_positions)} eşzamanlı pozisyon · Isolated margin</p>
        <p className="text-muted">Bütçe, botun tahsisidir. Testnet cüzdan bakiyesi değildir. Günlük risk açık pozisyonları ve işlem maliyetlerini kapsar.</p>
      </div>
      <DataReadiness data={data} />
      <SectionHeader title="Açık testnet pozisyonları" />
      <Positions items={data.positions ?? []} />
      <SectionHeader title="Gerçek piyasa simülasyonu" subtitle="Ücret ve kayma varsayımlarını içeren simülasyon sonuçları. Testnet emir sonuçlarından ayrı değerlendirilir." />
      <div className="metrics-grid">
        <MetricCard label="Simülasyon özsermayesi" value={money(data.shadow?.equity)} />
        <MetricCard label="Simülasyon gerçekleşmiş net kâr / zarar" value={money(data.shadow?.realized_pnl)} />
        <MetricCard label="Simülasyon kapanan işlem" value={data.shadow?.trades ?? '—'} />
      </div>
      <SectionHeader title="Kapanan işlemler" subtitle="Net sonuçlar komisyon ve funding sonrası gösterilir." />
      {trades.isError ? <p role="alert">İşlemler yüklenemedi: {trades.error.message}</p> : <Trades items={trades.data?.items ?? []} />}
      <SectionHeader title="Karar ve işlem günlüğü" />
      {events.isError && <p role="alert">Günlük yüklenemedi: {events.error.message}</p>}
      {!events.isError && !events.data?.items?.length && <p className="text-muted">Henüz kayıt yok.</p>}
      <ul style={{ listStyle: 'none', padding: 0 }}>{events.data?.items?.map(event => <li key={event.id} className="card" style={{ padding: '12px 16px', marginBottom: 8 }}>
        <small className="text-muted">{time(event.timestamp)} · {event.environment} · {event.symbol ?? 'Bot'} · {event.kind}</small>
        <p>{event.message}</p>
      </li>)}</ul>
    </>}
  </div>;
}
