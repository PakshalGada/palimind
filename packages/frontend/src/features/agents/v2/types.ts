/** Wire types for the Agent OS v2 API. */

export type AgentStatusV2 =
  | 'idle'
  | 'working'
  | 'waiting'
  | 'paused'
  | 'disabled'
  | 'error';

export interface ReadinessV2 {
  ready: boolean;
  issues: string[];
  warnings: string[];
  provider?: {
    id: string;
    available: boolean;
    capabilities?: Record<string, unknown>;
    error?: string;
  };
}

export interface AgentCharterV2 {
  instructions: string;
  personality: string;
  success_criteria: string;
}

export interface AgentModelV2 {
  provider: string;
  model: string;
  effort: string;
  fallback?: { provider?: string; model?: string }[];
}

export interface AgentCapabilitiesV2 {
  tool_packs: string[];
  tools: string[];
  skills: string[];
  mcp_servers: string[];
  knowledge_scope: Record<string, unknown>;
  desk_profile: string;
}

export interface AgentPolicyV2 {
  autonomy: string;
  rules: Record<string, unknown>[];
  budgets: Record<string, unknown>;
  quiet_hours: Record<string, unknown>;
  max_concurrent: number;
}

export interface AgentV2 {
  id: string;
  name: string;
  display_name: string;
  role: string;
  description: string;
  avatar: { type?: string; [key: string]: unknown };
  status: AgentStatusV2;
  charter: AgentCharterV2;
  model: AgentModelV2;
  capabilities: AgentCapabilitiesV2;
  policy: AgentPolicyV2;
  workspace: { dir: string; project_id: string };
  memory_scope: string;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
  schema_version: number;
}

export interface AgentSummaryV2 extends AgentV2 {
  autonomy: string;
  active_goal: null | { id: string; title: string; progress: number };
  current_task: null | { id: string; title: string; run_id: string };
  last_run_at: number | null;
  next_run_at: number | null;
  unread: number;
  pinned: boolean;
  section: string;
  thread_id: string;
  readiness: ReadinessV2;
}

export interface ThreadV2 {
  id: string;
  agent_id: string;
  group_id: string;
  kind: string;
  provider_session_id: string;
  title: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface MessageV2 {
  id: string;
  thread_id: string;
  author_kind: 'user' | 'agent' | 'system' | string;
  author_id: string;
  role: 'user' | 'assistant' | 'system' | 'tool' | string;
  content: string;
  attachments: Record<string, unknown>[];
  task_id: string;
  reply_to: string;
  reactions: Record<string, unknown>[];
  created_at: string;
  edited_at: string | null;
  deleted_at: string | null;
}

export interface RunV2 {
  id: string;
  agent_id: string;
  task_id: string;
  thread_id: string;
  provider: string;
  model: string;
  status: 'queued' | 'running' | 'waiting' | 'completed' | 'failed' | 'cancelled';
  input: string;
  output: string;
  trace: Record<string, unknown>[];
  usage: Record<string, unknown>;
  artifacts: Record<string, unknown>[];
  error: string;
  started_at: string | null;
  finished_at: string | null;
  review_id: string;
  created_at: string;
  updated_at: string;
}

export interface AgentEventV2 {
  type: string;
  ts: number;
  data: Record<string, unknown>;
}

export interface LiveRunV2 {
  runId: string;
  threadId: string;
  status: 'working' | 'completed' | 'failed' | 'cancelled';
  text: string;
  steps: LiveStepV2[];
  error: string;
}

export interface LiveStepV2 {
  id: string;
  tool: string;
  status: 'running' | 'ok' | 'error';
  detail: string;
}

export interface AgentsRouteV2 {
  view: 'index' | 'agent';
  agentId: string | null;
}

export interface NewAgentPayloadV2 {
  name?: string;
  display_name: string;
  role: string;
  description?: string;
  instructions: string;
  model: { provider: string; model: string; effort?: string };
  policy: { autonomy: string };
  capabilities: { tool_packs: string[]; tools?: string[] };
}
