import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { SettingsPage } from './SettingsPage';
import type { ResearchControl } from '@/api/client';
import type { DashboardOverview, PlatformStatusResponse } from '@/types/settings';

vi.mock('@/api/client', () => ({
  api: {
    getResearchControl: vi.fn(),
    setResearchControl: vi.fn(),
    getDashboardOverview: vi.fn(),
    getPlatformStatus: vi.fn(),
    setMaintenanceMode: vi.fn(),
    setRiskMultiplier: vi.fn(),
    disableSymbol: vi.fn(),
    enableSymbol: vi.fn(),
  },
}));

import { api } from '@/api/client';

const control: ResearchControl = {
  enabled: true,
  model: 'qwen2.5:7b',
  backend: 'ollama',
  allowed_models: ['qwen2.5:7b', 'qwen2.5:14b'],
  allowed_backends: ['ollama', 'codex', 'cloudflare'],
  backends: {
    ollama: { models: ['qwen2.5:7b', 'qwen2.5:14b'], default_model: 'qwen2.5:7b' },
    codex: { models: ['default'], default_model: 'default' },
    cloudflare: {
      models: ['@cf/meta/llama-3.3-70b-instruct-fp8-fast'],
      default_model: '@cf/meta/llama-3.3-70b-instruct-fp8-fast',
    },
  },
};

const overview: DashboardOverview = {
  timestamp: '2026-07-07T10:00:00+00:00',
  environment: 'paper',
  risk_state: {
    environment: 'paper',
    kill_switch_active: false,
    kill_switch_reason: null,
    maintenance_mode: false,
    global_risk_multiplier: 1.0,
    disabled_symbols: ['DOGE-USDT'],
    updated_at: '2026-07-07T10:00:00+00:00',
  },
};

const platformStatus: PlatformStatusResponse = {
  action: 'platform_status',
  status: 'healthy',
  timestamp: '2026-07-07T10:00:00+00:00',
  details: {
    services: {
      'risk-engine-svc': { service: 'risk-engine-svc', status: 'ok' },
      'market-data-svc': { service: 'market-data-svc', status: 'ok' },
    },
  },
};

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <SettingsPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.mocked(api.getResearchControl).mockResolvedValue(control);
  vi.mocked(api.setResearchControl).mockResolvedValue(control);
  vi.mocked(api.getDashboardOverview).mockResolvedValue(overview);
  vi.mocked(api.getPlatformStatus).mockResolvedValue(platformStatus);
  vi.mocked(api.setMaintenanceMode).mockReset();
  vi.mocked(api.setRiskMultiplier).mockReset();
  vi.mocked(api.enableSymbol).mockReset();
});

describe('SettingsPage — AI analysis card', () => {
  test('renders available backends and the active model', async () => {
    renderPage();

    const backendSelect = (await screen.findByLabelText('Source')) as HTMLSelectElement;
    expect(backendSelect.value).toBe('ollama');
    expect(screen.getByRole('option', { name: 'codex' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'cloudflare' })).toBeInTheDocument();
    expect((screen.getByLabelText('Model') as HTMLSelectElement).value).toBe('qwen2.5:7b');
  });

  test('switching backend resets the model to its default and saves as one update', async () => {
    renderPage();
    const backendSelect = await screen.findByLabelText('Source');

    fireEvent.change(backendSelect, { target: { value: 'cloudflare' } });

    const modelSelect = screen.getByLabelText('Model') as HTMLSelectElement;
    expect(modelSelect.value).toBe('@cf/meta/llama-3.3-70b-instruct-fp8-fast');

    fireEvent.click(screen.getByRole('button', { name: 'Apply source & model' }));
    await waitFor(() => {
      expect(api.setResearchControl).toHaveBeenCalledWith({
        backend: 'cloudflare',
        model: '@cf/meta/llama-3.3-70b-instruct-fp8-fast',
      });
    });
  });

  test('enable toggle posts only the enabled flag', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Turn off' }));

    await waitFor(() => {
      expect(api.setResearchControl).toHaveBeenCalledWith({ enabled: false });
    });
  });
});

describe('SettingsPage — trading guards card', () => {
  test('maintenance change goes through the confirm dialog', async () => {
    vi.mocked(api.setMaintenanceMode).mockResolvedValue({
      action_id: 'a',
      action: 'maintenance_enabled',
      status: 'enabled',
      timestamp: '',
      details: {},
    });

    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Enter maintenance' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm' }));

    await waitFor(() => {
      expect(api.setMaintenanceMode).toHaveBeenCalledWith(true, 'paper');
    });
  });

  test('risk multiplier validates range before enabling Set', async () => {
    renderPage();
    const input = await screen.findByLabelText('New risk multiplier');
    const setBtn = screen.getByRole('button', { name: 'Set' });

    fireEvent.change(input, { target: { value: '3.5' } });
    expect(setBtn).toBeDisabled();

    fireEvent.change(input, { target: { value: '0.5' } });
    expect(setBtn).toBeEnabled();
  });

  test('disabled symbols render with re-enable action', async () => {
    vi.mocked(api.enableSymbol).mockResolvedValue({
      action_id: 'a',
      action: 'symbol_enabled',
      status: 'enabled',
      timestamp: '',
      details: {},
    });

    renderPage();
    expect(await screen.findByText('DOGE-USDT')).toBeInTheDocument();

    fireEvent.click(screen.getByTitle('Re-enable DOGE-USDT'));
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm' }));

    await waitFor(() => {
      expect(api.enableSymbol).toHaveBeenCalledWith('DOGE-USDT', 'paper');
    });
  });
});

describe('SettingsPage — platform status card', () => {
  test('lists service health', async () => {
    renderPage();

    expect(await screen.findByText('risk-engine-svc')).toBeInTheDocument();
    expect(screen.getByText('market-data-svc')).toBeInTheDocument();
  });
});
