import type { CitationLink, CitationPayload, CitationSource } from '../types';

/** A clickable timestamp inside a media file (video/audio transcript hit). */
export interface MediaCitation {
  file: string;
  start: number;
  end?: number | null;
  snippet?: string;
}

/** A document/section reference surfaced while streaming. */
export interface TextCitation {
  file: string;
  section?: string;
  snippet?: string;
  chunk_id?: number;
}

export interface VerificationReport {
  passed?: boolean;
  confidence?: number;
  reasoning?: string;
}

/** Token usage and a locally-computed cost estimate for one run. */
export interface TokenUsage {
  prompt_tokens: number;
  completion_tokens: number;
  estimated_cost_usd?: number;
}

export interface ApprovalPrompt {
  agentId: string;
  runId?: string;
  tool: string;
  args?: unknown;
  confidence?: number;
  reasoning?: string;
}

/** A media timestamp the viewer overlay should jump to. */
export interface VideoTarget {
  file: string;
  start: number;
  end?: number | null;
}

/** One source behind a FlashAsk answer. */
export interface AskMetaSource {
  file: string;
  title?: string;
  section?: string;
  page?: number | null;
  url?: string;
  source_id?: string;
}

/** Grounding metadata emitted by FlashAsk before `done`. */
export interface AskMeta {
  grounded: boolean;
  instant: boolean;
  early_exit: boolean;
  cached: boolean;
  consulted: number;
  total_files: number;
  sources: AskMetaSource[];
  passages: number;
  confidence: number;
  kind: string;
  model: string;
}

/** Timing breakdown for one Ask turn. */
export interface AskTimings {
  retrieve_ms: number;
  ttft_ms: number;
  total_ms: number;
  prompt_tokens: number;
  output_tokens: number;
  cached: boolean;
  kind: string;
  instant: boolean;
  early_exit: boolean;
  stages: Record<string, number>;
  model: string;
  consulted?: number;
  total_files?: number;
}

/**
 * Every SSE payload the chat stream can emit, discriminated on `type`.
 * Unknown orchestrator events are normalised to `{ type: 'orchestrator' }`
 * so the UI layer never has to string-match raw payloads.
 */
export type StreamEvent =
  /** First event of every chat stream: the session the turn is stored in. */
  | { type: 'session'; id?: string | null; stream_id?: string }
  | { type: 'token'; text?: string }
  | { type: 'thinking'; text?: string }
  | { type: 'reasoning'; text?: string }
  | { type: 'sources'; sources?: string[] }
  | { type: 'media_citations'; citations?: MediaCitation[] }
  | { type: 'citations'; citations?: TextCitation[] }
  | ({ type: 'citation_map' } & Partial<CitationPayload>)
  | {
      type: 'research_plan';
      plan_id?: string;
      query?: string;
      plan?: {
        subtopic_id?: number;
        title?: string;
        research_question?: string;
        search_queries?: string[];
      }[];
    }
  | { type: 'research_project'; project_id?: string; title?: string }
  | {
      type: 'search_plan';
      intent?: string;
      freshness?: string;
      entities?: string[];
      aspects?: {
        id?: number | string;
        title?: string;
        question?: string;
        status?: string;
        source_count?: number;
      }[];
    }
  | {
      type: 'search_query';
      aspect_id?: number | string;
      query?: string;
      status?: 'running' | 'done';
    }
  | {
      type: 'search_result';
      aspect_id?: number | string;
      query?: string;
      count?: number;
    }
  | {
      type: 'search_source';
      title?: string;
      url?: string;
      domain?: string;
      score?: number;
    }
  | { type: 'search_gap'; aspect_id?: number | string; question?: string }
  | {
      type: 'search_done';
      sources?: number;
      gaps?: string[];
      queries?: number;
      timings?: Record<string, number>;
      aspects?: { id?: number | string; status?: string; source_count?: number }[];
    }
  | {
      type: 'agent_progress';
      agent_id: number;
      status?: 'working' | 'complete';
      task?: string;
      label?: string;
    }
  | { type: 'agent_thinking'; agent_id: number; text?: string }
  | { type: 'agent:output_delta'; agent_id?: number; text?: string; reset?: boolean }
  | { type: 'agent:thought'; text?: string; iteration?: number }
  | { type: 'agent:tool_call'; tool?: string; args?: unknown }
  | { type: 'agent:tool_result'; tool?: string; result?: unknown }
  | {
      type: 'agent:todo';
      items?: { id?: string; label?: string; status?: string }[];
    }
  | { type: 'agent:effort'; level?: string; indicator?: string }
  | {
      type: 'agent:plan';
      plan_id?: string;
      steps?: unknown[];
      mode?: string;
      status?: string;
    }
  | { type: 'agent:verification'; report?: VerificationReport; attempt?: number }
  | { type: 'agent:needs_review'; report?: VerificationReport }
  | {
      type: 'agent:waiting_for_human';
      agent_id?: number | string;
      run_id?: string;
      tool?: string;
      args?: unknown;
      confidence?: number;
      reasoning?: string;
      threshold?: number;
    }
  | {
      type: 'agent:question';
      agent_id?: number | string;
      run_id?: string;
      question_id?: string;
      question?: string;
      options?: string[];
      allow_free_text?: boolean;
      created_at?: number;
    }
  | { type: 'agent:message'; text?: string }
  | { type: 'agent:token'; text?: string; reset?: boolean; stream?: boolean }
  | ({ type: 'agent:usage' } & Partial<TokenUsage>)
  | {
      type: 'agent:escalation';
      from?: string;
      to?: string;
      reason?: string;
      iteration?: number;
      skipped?: boolean;
    }
  | { type: 'agent:suggestions'; suggestions?: string[] }
  | { type: 'agent:activity'; label?: string; phase?: string }
  | {
      type: 'agent:model_notice';
      kind?: string;
      provider?: string;
      model?: string;
      action?: string;
      message?: string;
    }
  | {
      type: 'agent:completed';
      output?: string;
      status?: string;
      usage?: Partial<TokenUsage>;
      suggestions?: string[];
    }
  | { type: 'progress'; text?: string }
  | { type: 'answer_final'; text?: string }
  | ({ type: 'ask_meta' } & Partial<AskMeta>)
  | ({ type: 'ask_timings' } & Partial<AskTimings>)
  | { type: 'done' }
  | { type: 'error'; text?: string }
  | { type: 'orchestrator'; data: Record<string, unknown> };

export type StreamStatus = 'idle' | 'streaming' | 'done' | 'error';

export interface ModelNotice {
  kind: string;
  provider: string;
  model: string;
  action: string;
  message: string;
}

/** Everything the live assistant turn needs to render, nothing else. */
export interface StreamState {
  status: StreamStatus;
  /** Echoed user prompt (also used to hide the live turn on session switch). */
  userText: string;
  /** Regenerate turns already have their prompt in the transcript. */
  suppressUserEcho: boolean;
  /**
   * Session this turn belongs to: the one it was sent from, or (for a brand-new
   * chat) the id the server reports in its first `session` event. `null` until
   * known; the live turn only renders where `sessionId === activeSessionId`.
   */
  sessionId: string | null;
  /** Epoch ms when this run started; used for live elapsed labels. */
  startedAt: number | null;
  /** Short progress notes the agent sent with `say` during this turn. */
  progress: string[];
  /** Throttled display buffer; the raw buffer is kept by the stream engine. */
  answer: string;
  thinking: string;
  sources: string[];
  mediaCitations: MediaCitation[];
  textCitations: TextCitation[];
  citations: CitationPayload | null;
  approval: ApprovalPrompt | null;
  error: string | null;
  thoughtDuration: string | null;
  /** Tokens/cost for the live run, updated as model steps complete. */
  usage: TokenUsage | null;
  /** Suggested next actions after a settled answer. */
  suggestions: string[];
  /** Set when a run was escalated to a stronger model near the step limit. */
  escalation: string | null;
  /** Human label for the current agent step (Thinking, Reading files, …). */
  activityLabel: string | null;
  /** A provider/model problem that needs a user action. */
  modelNotice: ModelNotice | null;
  /** FlashAsk grounding + timing metadata for this turn. */
  askMeta: AskMeta | null;
  askTimings: AskTimings | null;
  answerStarted: boolean;
  /** Bumped on every visible change so consumers can auto-scroll cheaply. */
  revision: number;
}

export const initialStreamState: StreamState = {
  status: 'idle',
  userText: '',
  suppressUserEcho: false,
  sessionId: null,
  startedAt: null,
  progress: [],
  answer: '',
  thinking: '',
  sources: [],
  mediaCitations: [],
  textCitations: [],
  citations: null,
  approval: null,
  error: null,
  thoughtDuration: null,
  usage: null,
  suggestions: [],
  escalation: null,
  activityLabel: null,
  modelNotice: null,
  askMeta: null,
  askTimings: null,
  answerStarted: false,
  revision: 0,
};

export type StreamAction =
  | {
      type: 'start';
      userText: string;
      sessionId: string | null;
      suppressUserEcho?: boolean;
    }
  | { type: 'reset' }
  | { type: 'setSession'; sessionId: string }
  | { type: 'setAnswer'; text: string }
  | { type: 'appendProgress'; text: string }
  | { type: 'appendThinking'; text: string }
  | { type: 'setSources'; sources: string[] }
  | { type: 'setMediaCitations'; citations: MediaCitation[] }
  | { type: 'setTextCitations'; citations: TextCitation[] }
  | { type: 'setCitations'; citations: CitationPayload | null }
  | { type: 'setApproval'; approval: ApprovalPrompt | null }
  | { type: 'setUsage'; usage: TokenUsage | null }
  | { type: 'setSuggestions'; suggestions: string[] }
  | { type: 'setActivity'; label: string | null }
  | { type: 'setModelNotice'; notice: ModelNotice | null }
  | { type: 'setAskMeta'; meta: AskMeta | null }
  | { type: 'setAskTimings'; timings: AskTimings | null }
  | { type: 'setEscalation'; escalation: string | null }
  | { type: 'setDuration'; duration: string }
  | { type: 'answerStarted' }
  | { type: 'error'; text: string }
  | { type: 'finish'; status: 'done' | 'error' };

/** Build a CitationPayload from a citation_map event (fields are optional). */
export function citationPayloadFromEvent(
  event: Partial<CitationPayload> & { type: 'citation_map' },
): CitationPayload {
  return {
    text: event.text,
    citations: (event.citations ?? []) as CitationLink[],
    sources: (event.sources ?? []) as CitationSource[],
    bibliography: event.bibliography ?? '',
    accuracy: event.accuracy ?? 0,
    coverage: event.coverage ?? 0,
    mean_score: event.mean_score ?? 0,
    cited_markers: event.cited_markers ?? [],
  };
}

/** Normalise an untrusted SSE payload into a typed stream event. */
export function parseStreamEvent(raw: unknown): StreamEvent | null {
  if (!raw || typeof raw !== 'object') return null;
  const data = raw as Record<string, unknown>;
  const type = data.type;
  if (typeof type !== 'string' || !type) return null;
  if (type.startsWith('orchestrator:')) {
    return { type: 'orchestrator', data };
  }
  return data as unknown as StreamEvent;
}
