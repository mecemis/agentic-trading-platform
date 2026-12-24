import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { SettingsPage } from './SettingsPage';
import type { ResearchControl } from '@/api/client';
import type { DashboardOverview, PlatformStatusResponse } from '@/types/settings';

vi.mock('@/api/client', () => ({
  api: {
    getResearchControl: vi.fn(),
    setResearchControl: vi.fn(),
    getLlmSources: vi.fn(),
    getAiTasks: vi.fn(),
    setAiTask: vi.fn(),
    putLlmSource: vi.fn(),
    deleteLlmSource: vi.fn(),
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
  allowed_backends: ['ollama', 'anthropic', 'openai'],
  backends: {
    ollama: { models: ['qwen2.5:7b', 'qwen2.5:14b'], default_model: 'qwen2.5:7b' },
    anthropic: { models: ['claude-opus-5-5'], default_model: 'claude-opus-5-5' },
    openai: { models: ['openai/gpt-oss-120b'], default_model: 'openai/gpt-oss-120b' },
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
  portfolio: { error: 'not used by the settings page' },
  positions: [],
  active_strategies: [],
  snapshots: [],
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
  vi.mocked(api.getLlmSources).mockResolvedValue({ sources: [], key_env_prefix: 'LLM_KEY_' });
  vi.mocked(api.getAiTasks).mockResolvedValue({
    tasks: [{ task: 'advisor', backend: null, model: null, effective_backend: 'ollama', effective_model: 'qwen2.5:7b' }],
  });
  vi.mocked(api.getDashboardOverview).mockResolvedValue(overview);
  vi.mocked(api.getPlatformStatus).mockResolvedValue(platformStatus);
  vi.mocked(api.setMaintenanceMode).mockReset();
  vi.mocked(api.setRiskMultiplier).mockReset();
  vi.mocked(api.enableSymbol).mockReset();
});

describe('SettingsPage — AI analysis card', () => {
  test('renders available backends and the active model', async () => {
    renderPage();

    const card = await screen.findByTestId('ai-analysis-card');
    const backendSelect = (await within(card).findByLabelText('Source')) as HTMLSelectElement;
    expect(backendSelect.value).toBe('ollama');
    expect(within(card).getByRole('option', { name: 'anthropic' })).toBeInTheDocument();
    expect(within(card).getByRole('option', { name: 'openai' })).toBeInTheDocument();
    expect((within(card).getByLabelText('Model') as HTMLSelectElement).value).toBe('qwen2.5:7b');
  });

  test('switching backend resets the model to its default and saves as one update', async () => {
    renderPage();
    const card = await screen.findByTestId('ai-analysis-card');
    const backendSelect = await within(card).findByLabelText('Source');

    fireEvent.change(backendSelect, { target: { value: 'openai' } });

    const modelSelect = within(card).getByLabelText('Model') as HTMLSelectElement;
    expect(modelSelect.value).toBe('openai/gpt-oss-120b');

    fireEvent.click(screen.getByRole('button', { name: 'Apply source & model' }));
    await waitFor(() => {
      expect(api.setResearchControl).toHaveBeenCalledWith({
        backend: 'openai',
        model: 'openai/gpt-oss-120b',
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

  test('each AI job, the advisor included, gets its own source and model below it', async () => {
    renderPage();

    const jobs = await screen.findByTestId('ai-tasks-card');
    const advisor = await within(jobs).findByTestId('ai-task-advisor');
    expect(within(advisor).getByText('Advisor')).toBeInTheDocument();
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
