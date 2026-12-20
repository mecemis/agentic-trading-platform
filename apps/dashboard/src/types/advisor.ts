// The advisor's answer, as advisor-agent returns it (advisor_agent.api.AdvisorResponse).

export type AdvisorRoute = 'corpus' | 'live_status' | 'out_of_scope';

export interface AdvisorCall {
  readonly node: string;
  readonly model: string;
  readonly input_tokens: number;
  readonly output_tokens: number;
  readonly cost_usd: number;
  readonly seconds: number;
}

export interface AdvisorUsage {
  readonly input_tokens: number;
  readonly output_tokens: number;
  readonly cost_usd: number;
  readonly seconds: number;
  readonly calls: readonly AdvisorCall[];
}

export interface AdvisorResponse {
  readonly thread_id: string;
  readonly answer: string | null;
  readonly citations: readonly string[];
  readonly refused: boolean;
  readonly route: string | null;
  readonly trajectory: readonly string[];
  readonly tool: string | null;
  readonly clarification: string | null;
  readonly error: string | null;
  /** Fingerprint of the prompts that produced the answer. */
  readonly prompts: string;
  readonly usage?: AdvisorUsage | null;
  readonly trace_id?: string | null;
}

export interface AskBody {
  readonly question: string;
  readonly thread_id: string | null;
}

export interface ReplyBody {
  readonly thread_id: string;
  readonly text: string;
}
