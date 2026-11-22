import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { FlowTraderPage } from './FlowTraderPage';
import { flowTraderApi } from '@/api/flowTrader';

vi.mock('@/api/flowTrader', () => ({ flowTraderApi: { status: vi.fn(), events: vi.fn(), trades: vi.fn(), control: vi.fn() } }));

const status = {
  environment: 'testnet' as const, real_money: false as const, state: 'stopped' as const,
  capital: 1000, equity: 1001, daily_pnl: 1, positions: [], reason: '', ready: true, credentials_configured: true,
  settings: { risk_fraction: .005, daily_stop_fraction: .03, hard_stop_fraction: .2, max_leverage: 3, max_positions: 2 },
  feed: {}, model: {}, shadow: { equity: 1002, realized_pnl: 2, trades: 0 }, updated_at: '2026-09-07T12:00:00Z',
};

function renderPage() {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })}><FlowTraderPage /></QueryClientProvider>);
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(flowTraderApi.status).mockResolvedValue(status);
  vi.mocked(flowTraderApi.events).mockResolvedValue({ items: [] });
  vi.mocked(flowTraderApi.trades).mockResolvedValue({ items: [] });
  vi.mocked(flowTraderApi.control).mockResolvedValue({ ...status, state: 'running' });
});

describe('FlowTraderPage', () => {
  test('separates testnet allocation from shadow results and shows no invented model confidence', async () => {
    renderPage();
    expect(await screen.findByRole('button', { name: 'Testnet botunu başlat' })).toBeEnabled();
    expect(screen.getByText('Binance Futures Testnet')).toBeInTheDocument();
    expect(screen.getByText('Bota ayrılan bütçe')).toBeInTheDocument();
    expect(screen.getByText('Gerçek piyasa simülasyonu')).toBeInTheDocument();
    expect(screen.getByText(/AI doğrulama verisi bekleniyor/)).toBeInTheDocument();
    expect(screen.getByText(/Günlük erken durdurma: %3/)).toBeInTheDocument();
  });

  test('start invokes only the testnet action and disables duplicate actions while pending', async () => {
    vi.mocked(flowTraderApi.control).mockImplementation(() => new Promise(() => {}));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Testnet botunu başlat' }));
    await waitFor(() => expect(flowTraderApi.control).toHaveBeenCalledWith('start'));
    expect(screen.getByRole('button', { name: 'Testnet botunu başlat' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Yeni girişleri durdur' })).toBeDisabled();
  });

  test('pause and flatten remain different actions with open-position management explained', async () => {
    vi.mocked(flowTraderApi.status).mockResolvedValue({ ...status, state: 'running' });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Yeni girişleri durdur' }));
    await waitFor(() => expect(flowTraderApi.control).toHaveBeenCalledWith('pause'));
    expect(screen.getByText(/Açık pozisyonların stop ve çıkış yönetimi sürer/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Tüm testnet pozisyonlarını kapat' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Tüm testnet pozisyonlarını kapat' }));
    await waitFor(() => expect(flowTraderApi.control).toHaveBeenCalledWith('flatten'));
  });

  test('missing readiness prevents start while preserving risk-reducing controls', async () => {
    vi.mocked(flowTraderApi.status).mockResolvedValue({ ...status, state: 'running', ready: false, reason: 'Order book bekleniyor' });
    renderPage();
    expect(await screen.findByText('Order book bekleniyor')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Testnet botunu başlat' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Yeni girişleri durdur' })).toBeEnabled();
  });

  test('shows load errors without offering trading controls', async () => {
    vi.mocked(flowTraderApi.status).mockRejectedValue(new Error('Servise ulaşılamıyor'));
    renderPage();
    expect(await screen.findByRole('alert')).toHaveTextContent('Servise ulaşılamıyor');
    expect(screen.queryByRole('button', { name: 'Testnet botunu başlat' })).not.toBeInTheDocument();
  });

  test('shows backend control errors', async () => {
    vi.mocked(flowTraderApi.control).mockRejectedValue(new Error('Günlük risk sınırı aşıldı'));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Testnet botunu başlat' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Günlük risk sınırı aşıldı');
  });

  test('a halted bot can request backend revalidation without labelling every halt a risk breach', async () => {
    vi.mocked(flowTraderApi.status).mockResolvedValue({ ...status, state: 'halted', reason: 'ExchangeError: geçici bağlantı hatası' });
    vi.mocked(flowTraderApi.control).mockRejectedValue(new Error('Pozisyon sahipliği henüz doğrulanamadı'));
    renderPage();
    const start = await screen.findByRole('button', { name: 'Testnet botunu başlat' });
    expect(start).toBeEnabled();
    expect(screen.queryByText('Risk sınırında durduruldu')).not.toBeInTheDocument();
    expect(screen.getByText('ExchangeError: geçici bağlantı hatası')).toBeInTheDocument();
    fireEvent.click(start);
    await waitFor(() => expect(flowTraderApi.control).toHaveBeenCalledWith('start'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Pozisyon sahipliği henüz doğrulanamadı');
  });

  test.each([
    { ready: false, credentials_configured: true },
    { ready: true, credentials_configured: false },
  ])('halted recovery still needs feed readiness and credentials: %j', async readiness => {
    vi.mocked(flowTraderApi.status).mockResolvedValue({ ...status, state: 'halted', ...readiness });
    renderPage();
    expect(await screen.findByRole('button', { name: 'Testnet botunu başlat' })).toBeDisabled();
    expect(flowTraderApi.control).not.toHaveBeenCalled();
  });

  test('renders positions, fee accounting and decision events', async () => {
    vi.mocked(flowTraderApi.status).mockResolvedValue({ ...status, positions: [{ symbol: 'BTCUSDT', side: 'long', quantity: .01, entry: 100000, mark: 100100, stop: 99400, target: 101000, unrealized_pnl: 1, environment: 'testnet' }] });
    vi.mocked(flowTraderApi.events).mockResolvedValue({ items: [{ id: 'e1', timestamp: status.updated_at, environment: 'testnet', symbol: 'BTCUSDT', kind: 'entry', message: 'Akış kırılımı doğrulandı', details: {} }] });
    vi.mocked(flowTraderApi.trades).mockResolvedValue({ items: [{ id: 't1', symbol: 'ETHUSDT', environment: 'testnet', side: 'long', entry: 3000, exit: 3010, quantity: 1, net_pnl: 9, fees: 1, funding: 0, reason: 'Hedef', opened_at: status.updated_at, closed_at: status.updated_at }] });
    renderPage();
    expect(await screen.findByText('Akış kırılımı doğrulandı')).toBeInTheDocument();
    expect(within(screen.getByRole('table', { name: 'Açık testnet pozisyonları' })).getByText('BTCUSDT')).toBeInTheDocument();
    expect(within(screen.getByRole('table', { name: 'Kapanan işlemler' })).getByText('ETHUSDT')).toBeInTheDocument();
    expect(screen.getByText('Komisyon')).toBeInTheDocument();
  });

  test('blocks all controls when the response is not verified testnet', async () => {
    vi.mocked(flowTraderApi.status).mockResolvedValue({ ...status, real_money: true } as unknown as typeof status);
    renderPage();
    expect(await screen.findByRole('alert')).toHaveTextContent('Testnet yalıtımı doğrulanamadı');
    expect(screen.queryByRole('button', { name: 'Testnet botunu başlat' })).not.toBeInTheDocument();
  });

  test('shows per-pair readiness and measured training progress', async () => {
    vi.mocked(flowTraderApi.status).mockResolvedValue({ ...status,
      model: { state: 'collecting', samples: 5, min_samples: 120, reason: 'insufficient_closed_shadow_trades' },
      feed: { environments: { testnet: { BTCUSDT: { ready: false, reason: 'book_stale', book_age_seconds: 12 } } } },
    });
    renderPage();
    expect(await screen.findByText('BTCUSDT')).toBeInTheDocument();
    expect(screen.getByText(/5 \/ 120 kapanan simülasyon işlemi/)).toBeInTheDocument();
    expect(screen.getByText('book_stale')).toBeInTheDocument();
  });

  test('optional fields may be absent and auxiliary failures remain visible', async () => {
    vi.mocked(flowTraderApi.status).mockResolvedValue({ environment: 'testnet', real_money: false, state: 'stopped' });
    vi.mocked(flowTraderApi.events).mockRejectedValue(new Error('Günlük bağlantısı kapalı'));
    vi.mocked(flowTraderApi.trades).mockRejectedValue(new Error('İşlem bağlantısı kapalı'));
    renderPage();
    await waitFor(() => expect(screen.getAllByRole('alert')).toHaveLength(2));
    expect(screen.getByRole('button', { name: 'Testnet botunu başlat' })).toBeDisabled();
  });
});
