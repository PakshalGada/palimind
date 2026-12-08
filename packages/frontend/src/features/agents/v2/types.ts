/** Wire types for the Agent OS v2 API. */

import type { AgentAvatarV2 } from '../../../bots/config';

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
  account_id?: string;
  fallback?: { provider?: string; model?: string }[];
}

export interface ModelCatalogRowV2 {
  id: string;
  provider: string;
  name?: string;
  account_id?: string;
  account_label?: string;
  free?: boolean;
  capabilities?: Record<string, unknown>;
  source?: string;
}

export interface ModelCatalogV2 {
  providers: { id: string; available: boolean; [key: string]: unknown }[];
  accounts: ProviderAccountV2[];
  models: ModelCatalogRowV2[];
}

export interface ProviderAccountV2 {
  id: string;
  provider: string;
  label: string;
  base_url: string;
  default_model: string;
  models: string[];
  config_dir?: string;
  env?: Record<string, string>;
  has_key: boolean;
  key_last4: string;
  created_at: number;
  updated_at: number;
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
  avatar: AgentAvatarV2;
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
  /** The one persistent chat conversation. Task/routine threads are excluded. */
  chat_thread_id?: string;
  last_message?: {
    role: string;
    text: string;
    at: string;
  } | null;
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

export interface MessageReactionV2 {
  emoji: string;
  actor_kind: string;
  actor_id: string;
  created_at?: string;
}

export interface ReactionGroupV2 {
  emoji: string;
  count: number;
  actors: { kind: string; id: string }[];
}

export interface ReactionResponseV2 {
  message: MessageV2;
  reactions: ReactionGroupV2[];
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
  reactions: MessageReactionV2[];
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

export interface TraceItemV2 {
  index: number;
  kind: 'thought' | 'tool' | 'memory' | 'skill' | 'waiting' | 'step' | string;
  type: string;
  label: string;
  phase: string;
  tool: string;
  status: string;
  duration_ms: number;
  output: string;
  error: string;
  at: number | null;
}

export interface TurnTraceV2 {
  run_id: string;
  thread_id: string;
  agent_id: string;
  status: string;
  output: string;
  error: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number;
  usage: {
    prompt_tokens: number;
    completion_tokens: number;
    estimated_cost_usd: number;
    cpu_ms: number;
    peak_memory_kb: number;
  };
  items: TraceItemV2[];
}

export interface TransferPlanAgentV2 {
  name: string;
  target_name: string;
  id: string;
  action: 'created' | 'updated' | 'renamed' | 'skipped' | string;
  triggers: number;
  memories: number;
  secrets_removed: number;
}

export interface TransferPreviewV2 {
  format: string;
  version: number;
  conflict: string;
  agents: TransferPlanAgentV2[];
  count: number;
  secrets_removed: number;
}

export interface TransferPullV2 {
  status: string;
  remote: string;
  preview: TransferPreviewV2;
  result?: Record<string, unknown>;
}

export interface TransferPushV2 {
  status: string;
  remote: string;
  bytes: number;
  result: Record<string, unknown>;
}

export interface AgentEventV2 {
  type: string;
  ts: number;
  data: Record<string, unknown>;
}

export interface LiveRunV2 {
  runId: string;
  threadId: string;
  status: 'working' | 'waiting' | 'completed' | 'failed' | 'cancelled';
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

export type AgentTabV2 = 'home' | 'chat' | 'work' | 'desk' | 'files' | 'settings';

export interface GoalV2 {
  id: string;
  agent_id: string;
  title: string;
  intent: string;
  success_criteria: string;
  status: 'active' | 'paused' | 'completed' | 'failed';
  cadence: string;
  schedule: string;
  trigger_id: string;
  autonomy: string;
  budget: Record<string, unknown>;
  progress: number;
  next_review_at: string | null;
  created_at: string;
  closed_at: string | null;
  agent: { id: string; name: string; display_name: string };
  counts: { total?: number; completed?: number; review?: number; [key: string]: number | undefined };
}

export interface TaskV2 {
  id: string;
  agent_id: string;
  goal_id: string;
  group_id: string;
  thread_id: string;
  title: string;
  brief: string;
  status:
    | 'backlog'
    | 'queued'
    | 'running'
    | 'waiting'
    | 'review'
    | 'completed'
    | 'failed'
    | 'cancelled';
  priority: number;
  origin: 'user' | 'trigger' | 'agent' | 'channel' | 'routine';
  parent_task_id: string;
  due_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  error: string;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  agent: { id: string; name: string; display_name: string };
  goal: null | { id: string; title: string; status: string; progress: number };
  latest_run: RunV2 | null;
  latest_run_id: string;
  latest_run_status: string;
  pending_review: ReviewV2 | null;
  runs: RunV2[];
  open: boolean;
  due_epoch: number | null;
}

export interface WorkResponseV2 {
  tasks: TaskV2[];
  next_cursor: string;
}

export interface GoalsResponseV2 {
  goals: GoalV2[];
  next_cursor: string;
}

export type ComposerModeV2 = 'message' | 'task' | 'goal';

export type PolicyDecisionV2 = 'allow' | 'ask' | 'block';

export interface PolicyMatrixRowV2 {
  action_class: string;
  decision: PolicyDecisionV2;
  default: PolicyDecisionV2;
  scope: string;
}

export interface UsageSummaryV2 {
  agent_id: string;
  period: string;
  usage: {
    runs: number;
    completed: number;
    tokens: number;
    cost: number;
    minutes: number;
    cpu_ms: number;
    peak_memory_kb: number;
  };
  budgets: Record<string, number>;
  state: { decision: string; reason: string; ratio: number; ask_at: number };
}

export interface AuditEntryV2 {
  id: string;
  agent_id: string;
  run_id: string;
  task_id: string;
  tool: string;
  args_digest: string;
  action_class: string;
  decision: string;
  scope: string;
  user_decision: string;
  reason: string;
  created_at: string;
}

export interface TriggerV2 {  id: string;
  target_type: string;
  target_id: string;
  kind: string;
  schedule: string;
  filter: Record<string, unknown>;
  template: string;
  enabled: boolean;
  quiet_hours: Record<string, unknown>;
  missed_run_policy: string;
  next_fire_at: string | null;
  last_fire_at: string | null;
  created_at: string;
  agent: { id: string; name: string; display_name: string };
  goal: null | { id: string; title: string; status: string };
  label: string;
  schedule_label: string;
}

export interface DeskActionV2 {
  id: string;
  agent_id: string;
  run_id: string;
  kind: string;
  action: string;
  target: string;
  detail: string;
  screenshot: string;
  created_at: string;
}

export interface DeskFrameV2 {
  available: boolean;
  image?: string;
  path?: string;
  width?: number;
  height?: number;
  error?: string;
  captured_at?: string;
}

export interface DeskViewV2 {
  agent_id: string;
  state: { agent_id: string; state: string; takeover: string; detail: string; updated_at: string };
  desktop: { enabled: boolean; state: string; takeover: string };
  browser: { id: string; name: string; tabs: Record<string, unknown>[] };
  frame: { available: boolean; path: string };
  actions: DeskActionV2[];
  workspace: {
    files: { name: string; path: string; size: number }[];
    artifacts: Record<string, unknown>[];
    root: string;
  };
  artifacts: Record<string, unknown>[];
  open_files: { name: string; path: string; size: number }[];
}

export interface TeachStepV2 {
  id: string;
  tool: string;
  action: string;
  kind: string;
  target: string;
  value: string;
  variable: string;
  requires_input: boolean;
  sensitive: boolean;
  args: Record<string, unknown>;
  at: string;
  screenshot: string;
  verification?: { kind: string; value: string };
}

export interface TeachDraftV2 {
  title: string;
  steps: TeachStepV2[];
  variables: Record<string, { type: string; example?: string }>;
  preconditions: string[];
  verification: Record<string, unknown>;
  version: number;
  created_at: string;
}

export interface TeachSessionV2 {
  id: string;
  agent_id: string;
  title: string;
  status: 'recording' | 'draft' | 'saved';
  actions: Record<string, unknown>[];
  draft: TeachDraftV2 | Record<string, never>;
  skill_id: string;
  created_at: string;
  updated_at: string;
}

export interface OptionFieldV2 {
  key: string;
  label: string;
}

export interface MemoryItemV2 {
  id: string;
  agent_id: string;
  content: string;
  scope: string;
  type: string;
  source: string;
  confidence: number;
  status: string;
  last_used_at: string | null;
  expires_at: string | null;
  created_at: string;
}

export interface GroupMemberV2 {
  agent_id: string;
  role: string;
  joined_at?: string;
  agent: { id: string; name: string; display_name: string };
}

export interface GroupV2 {
  id: string;
  kind: 'team' | 'channel';
  name: string;
  purpose: string;
  lead_agent_id: string;
  lead: { id: string; name: string; display_name: string };
  members: GroupMemberV2[];
  status: string;
  memory: Record<string, unknown>;
  created_at: string;
  task_count: number;
  message_count: number;
}

export interface GroupTimelineItemV2 {
  kind: 'message' | 'task';
  id: string;
  at: string;
  text: string;
  author?: { id: string; name: string; display_name: string };
  owner?: { id: string; name: string; display_name: string };
  status?: string;
  task_id?: string;
}

export interface AgentSettingsV2 {
  agent: AgentV2;
  readiness: ReadinessV2;
  policy: {
    agent_id: string;
    autonomy: string;
    matrix: PolicyMatrixRowV2[];
    rules: Record<string, unknown>[];
    budgets: Record<string, number>;
    quiet_hours: Record<string, unknown>;
    max_concurrent: number;
    audit: AuditEntryV2[];
    audit_counts: Record<string, number>;
  };
  usage: UsageSummaryV2;
  capabilities: { tools: { name: string; description: string; action_classes?: string[] }[] };
  memory: MemoryItemV2[];
}

export interface AgentsRouteV2 {
  view: 'index' | 'agent' | 'work' | 'group';
  agentId: string | null;
  groupId?: string | null;
  tab: AgentTabV2;
}

export type ReviewKindV2 = 'approval' | 'outcome' | 'question' | 'takeover';
export type ReviewStatusV2 = 'pending' | 'approved' | 'changes' | 'blocked';

export interface ReviewV2 {
  id: string;
  run_id: string;
  agent_id: string;
  agent_name: string;
  thread_id: string;
  task_id: string;
  run_status: string;
  thread_title: string;
  kind: ReviewKindV2;
  title: string;
  summary: string;
  evidence: {
    tool?: string;
    args?: Record<string, unknown>;
    action_class?: string;
    resource?: string;
    summary?: string;
    question?: string;
    options?: string[];
    [key: string]: unknown;
  };
  status: ReviewStatusV2;
  decision: string;
  decided_at: string | null;
  decided_by: string;
  created_at: string;
  age_seconds: number;
}

export interface WorkingRunV2 {
  run_id: string;
  agent: { id: string; name: string; display_name: string; status?: string; model?: Record<string, unknown> };
  thread_id: string;
  task_id: string;
  title: string;
  step: string;
  started_at: string | null;
  started_epoch: number | null;
  usage: Record<string, unknown>;
  controls: { stop: boolean; steer: boolean; desk: boolean };
}

export interface OutcomeV2 {
  run_id: string;
  agent: { id: string; name: string; display_name: string };
  thread_id: string;
  title: string;
  summary: string;
  output: string;
  finished_at: string | null;
  finished_epoch: number | null;
  artifacts: Record<string, unknown>[];
  review_id: string;
  needs_review: boolean;
}

export interface UpcomingV2 {
  trigger_id: string;
  target_type: string;
  target_id: string;
  agent: { id: string; name: string; display_name: string };
  kind: string;
  schedule: string;
  template: string;
  next_fire_at: string | null;
  next_fire_epoch: number | null;
  label: string;
}

export interface ControlRoomV2 {
  counts: {
    agents: number;
    working: number;
    needs_you: number;
    scheduled: number;
    budget_used: number;
  };
  needs_you: ReviewV2[];
  working: WorkingRunV2[];
  upcoming: UpcomingV2[];
  outcomes: OutcomeV2[];
  agents: AgentSummaryV2[];
}

export interface AgentHomeNowV2 {
  task: null | { id: string; title: string };
  run: RunV2 | null;
  plan: { label: string; status: string; kind: string }[];
  step: string;
  usage: Record<string, unknown>;
  controls: { stop: boolean; steer: boolean; desk: boolean };
  waiting_review?: ReviewV2 | null;
}

export interface AgentHomeV2 {
  agent: AgentV2;
  readiness: ReadinessV2;
  now: AgentHomeNowV2;
  goals: Record<string, unknown>[];
  outcomes: OutcomeV2[];
  activity: { at: string; kind: string; label: string; status: string; run_id: string }[];
  schedule: { trigger_id: string; label: string; schedule: string; next_fire_at: string | null; kind: string }[];
  memory: Record<string, unknown>[];
  workspace: {
    files: { name: string; path: string; size: number }[];
    artifacts: Record<string, unknown>[];
    root: string;
  };
  capabilities: {
    tools: { name: string; description: string; permissions?: string[]; action_classes?: string[] }[];
    skills: string[];
    mcp_servers: string[];
  };
  threads: ThreadV2[];
}

export interface NewAgentPayloadV2 {
  name?: string;
  display_name: string;
  role: string;
  description?: string;
  instructions: string;
  avatar?: AgentAvatarV2;
  model: { provider: string; model: string; effort?: string };
  policy: { autonomy: string };
  capabilities: { tool_packs: string[]; tools?: string[] };
}
