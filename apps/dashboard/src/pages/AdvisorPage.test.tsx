import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { AdvisorPage } from './AdvisorPage';
import type { AdvisorResponse } from '@/types/advisor';

vi.mock('@/api/advisor', () => ({
  advisorApi: { ask: vi.fn(), reply: vi.fn() },
}));

import { advisorApi } from '@/api/advisor';

const answered: AdvisorResponse = {
  thread_id: 't1',
  answer: 'New intents are rejected; closes still pass.',
  citations: ['apps/risk-engine-svc/src/risk_engine_svc/checks.py::check_kill_switch'],
  refused: false,
  route: 'corpus',
  trajectory: ['guard_in', 'rewrite', 'router', 'retrieve', 'synthesize', 'remember'],
  tool: null,
  clarification: null,
  error: null,
  prompts: 'p1a2b3',
  usage: {
    input_tokens: 1300,
    output_tokens: 140,
    cost_usd: 0,
    seconds: 21.4,
    calls: [
      { node: 'router', model: 'qwen2.5:14b', input_tokens: 300, output_tokens: 20, cost_usd: 0, seconds: 4.1 },
      { node: 'synthesize', model: 'qwen2.5:14b', input_tokens: 1000, output_tokens: 120, cost_usd: 0, seconds: 17.3 },
    ],
  },
  trace_id: 'abc123',
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AdvisorPage />
    </QueryClientProvider>,
  );
}

function ask(text: string) {
  fireEvent.change(screen.getByLabelText('Your question'), { target: { value: text } });
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
}

describe('AdvisorPage', () => {
  beforeEach(() => {
    vi.mocked(advisorApi.ask).mockReset();
    vi.mocked(advisorApi.reply).mockReset();
  });

  test('says up front that the advisor reads and cannot act', () => {
    renderPage();

    expect(screen.getByText(/cannot change anything/i)).toBeInTheDocument();
  });

  test('shows the answer with its sources, route and what it cost', async () => {
    vi.mocked(advisorApi.ask).mockResolvedValue(answered);
    renderPage();

    ask('What does the kill switch block?');

    expect(await screen.findByText(answered.answer!)).toBeInTheDocument();
    expect(screen.getByText('What does the kill switch block?')).toBeInTheDocument();
    expect(screen.getByText(answered.citations[0])).toBeInTheDocument();
    expect(screen.getByText('docs and code')).toBeInTheDocument();
    expect(screen.getByText(/2 model calls/)).toBeInTheDocument();
    expect(screen.getByText(/1,440 tokens/)).toBeInTheDocument();
    expect(screen.getByText(/21\.4 s/)).toBeInTheDocument();
    expect(screen.queryByText(/\$0\.0000/)).not.toBeInTheDocument();
    expect(advisorApi.ask).toHaveBeenCalledWith({ question: 'What does the kill switch block?', thread_id: null });
  });

  test('follow-ups stay in the same conversation', async () => {
    vi.mocked(advisorApi.ask).mockResolvedValue(answered);
    renderPage();

    ask('First?');
    await screen.findByText(answered.answer!);
    ask('And then?');

    await waitFor(() => expect(advisorApi.ask).toHaveBeenLastCalledWith({ question: 'And then?', thread_id: 't1' }));
  });

  test('a clarifying question is shown and the next message answers it', async () => {
    vi.mocked(advisorApi.ask).mockResolvedValue({
      ...answered,
      answer: null,
      citations: [],
      route: null,
      clarification: 'Which strategy do you mean?',
    });
    vi.mocked(advisorApi.reply).mockResolvedValue(answered);
    renderPage();

    ask('Is it approved?');
    expect(await screen.findByText('Which strategy do you mean?')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Your reply'), { target: { value: 'the momentum one' } });
    fireEvent.click(screen.getByRole('button', { name: 'Reply' }));

    await waitFor(() => expect(advisorApi.reply).toHaveBeenCalledWith({ thread_id: 't1', text: 'the momentum one' }));
  });

  test('a refusal is labelled as one', async () => {
    vi.mocked(advisorApi.ask).mockResolvedValue({
      ...answered,
      answer: 'I can only answer questions about this platform.',
      citations: [],
      refused: true,
      route: 'out_of_scope',
    });
    renderPage();

    ask('Buy BTC now');

    expect(await screen.findByText('declined')).toBeInTheDocument();
  });

  test('an advisor that is not running shows how to start it', async () => {
    vi.mocked(advisorApi.ask).mockRejectedValue(new Error('advisor is not running: start it with `uv run advisor serve`'));
    renderPage();

    ask('Anything?');

    expect(await screen.findByText(/advisor is not running/)).toBeInTheDocument();
  });

  test('a new conversation clears the thread', async () => {
    vi.mocked(advisorApi.ask).mockResolvedValue(answered);
    renderPage();

    ask('First?');
    await screen.findByText(answered.answer!);
    fireEvent.click(screen.getByRole('button', { name: 'New conversation' }));
    ask('Fresh?');

    expect(screen.queryByText(answered.answer!)).not.toBeInTheDocument();
    await waitFor(() => expect(advisorApi.ask).toHaveBeenLastCalledWith({ question: 'Fresh?', thread_id: null }));
  });

  test('an example question can be asked with one click', async () => {
    vi.mocked(advisorApi.ask).mockResolvedValue(answered);
    renderPage();

    fireEvent.click(screen.getByRole('button', { name: 'Is the kill switch on right now?' }));

    await waitFor(() =>
      expect(advisorApi.ask).toHaveBeenCalledWith({ question: 'Is the kill switch on right now?', thread_id: null }),
    );
  });

  test('a paid model shows what the answer cost', async () => {
    vi.mocked(advisorApi.ask).mockResolvedValue({ ...answered, usage: { ...answered.usage!, cost_usd: 0.0123 } });
    renderPage();

    ask('Cost?');

    expect(await screen.findByText(/\$0\.0123/)).toBeInTheDocument();
  });
});
