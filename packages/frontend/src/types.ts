import type { BotAvatarConfig } from './bots/config';

export interface Field {
  path: string;
}

export interface KnowledgeSpace {
  id: string;
  name: string;
  slug: string;
  root: string;
  kind: 'managed' | 'linked' | 'project';
  source_dir: string;
  icon: string;
  created_at?: number;
  updated_at?: number;
}

export interface KnowledgeSource {
  id: string;
  kind: 'web' | 'text' | 'file' | 'feed' | string;
  url: string;
  canonical_url: string;
  title: string;
  author: string;
  site: string;
  published_at: string;
  fetched_at: number | null;
  etag: string;
  last_modified: string;
  content_hash: string;
  file_path: string;
  snapshot_path: string;
  status: 'queued' | 'fetching' | 'extracting' | 'writing' | 'ready' | 'failed' | 'blocked' | 'not_modified' | string;
  error: string;
  note: string;
  tags: string[];
  reading_state: 'unread' | 'reading' | 'read' | 'archived' | string;
  favorite: boolean;
  refresh_interval: number;
  last_checked: number | null;
  parent_id: string;
  change_summary: string;
  local_only: boolean;
  redacted: boolean;
  created_at?: number;
  updated_at?: number;
}

export interface SourceCollection {
  id: string;
  name: string;
  description: string;
  source_count: number;
}

export interface Session {
  id: string;
  name: string;
  created_at?: number;
  last_read_message_id?: number;
  /** Tip of the visible transcript (branching). */
  active_leaf?: number;
  /** Alternative children per fork point, keyed by parent message id. */
  branches?: Record<string, BranchChild[]>;
  messages: Message[];
}

/** One alternative continuation hanging off a fork point. */
export interface BranchChild {
  message_id: number;
  leaf_id: number;
  timestamp?: number;
  label?: string;
  active?: boolean;
}

export interface ChatAttachment {
  id: string;
  name: string;
  mime?: string;
  size?: number;
  kind?: 'image' | 'pdf' | 'text' | 'audio' | 'video' | 'file' | string;
  sha256?: string;
  created_at?: number;
}

export interface Message {
  id?: number;
  role: 'user' | 'system';
  content: string;
  timestamp?: number;
  sources?: string[];
  citations?: CitationPayload;
  reply_to?: number;
  edited_at?: number;
  deleted_at?: number;
  reactions?: { id?: string; emoji: string; actor_kind?: string; actor_id?: string }[];
  suggestions?: string[];
  /** Files attached to a user turn (name, kind, size, upload id). */
  attachments?: ChatAttachment[];
  /** Which agent produced an assistant turn (multi-agent chats). */
  mode_params?: { agent_name?: string; agent_id?: string; [key: string]: unknown };
}

export interface CitationSource {
  marker: number;
  title: string;
  kind: 'web' | 'document' | 'media' | 'agent' | string;
  url: string;
  file: string;
  section: string;
  snippet: string;
  content: string;
  score: number;
  /** Saved-source id when this file came from the sources table. */
  source_id?: string;
}

export interface CitationLink {
  marker: number;
  source_id: string;
  sentence: string;
  score: number;
}

export interface CitationPayload {
  text?: string;
  citations: CitationLink[];
  sources: CitationSource[];
  bibliography: string;
  accuracy: number;
  coverage: number;
  mean_score: number;
  cited_markers: number[];
}

// ── First-class projects (isolated sessions, KB and artifacts) ───────────

export type ProjectScope = `project:${string}`;

export interface ProjectArtifactVersion {
  version: number;
  created_at: number;
  size: number;
  checksum: string;
  filename: string;
  mime_type: string;
}

/** Local vault version metadata (content bodies live in IndexedDB). */
export interface ArtifactVersion {
  id: string;
  artifactId: string;
  savedAt: number;
  note?: string;
  size?: number;
  autosaved?: boolean;
}

export interface ProjectArtifact {
  id: string;
  project_id: string;
  title: string;
  type: string;
  language: string;
  description: string;
  size: number;
  current_version: number;
  created_at: number;
  updated_at: number;
  versions: ProjectArtifactVersion[];
  metadata: Record<string, unknown>;
  source?: string;
  session_id?: string;
  message_id?: string;
  /** Present when fetching a single artifact. */
  content?: string;
  /** Version returned with `content` (defaults to the current version). */
  version?: number;
}

/** Summary returned by the global artifact library. */
export interface LibraryArtifact {
  id: string;
  title: string;
  type: string;
  language: string;
  description: string;
  project_id: string;
  source: string;
  size: number;
  /** Number of stored snapshots (content that was replaced by newer saves). */
  version_count?: number;
  /** Highest stored version number; 0 when the artifact has no history. */
  current_version?: number;
  created_at: number;
  updated_at: number;
  content?: string;
}

/** Version summary returned by `GET /api/artifacts/{id}/versions`. */
export interface RegistryArtifactVersion {
  version: number;
  saved_at: number;
  size: number;
  note?: string;
}

export interface ProjectKbMeta {
  last_synced_at?: number;
  indexed_files?: number;
  deleted_files?: number;
  unchanged_files?: number;
  chunks_indexed?: number;
  file_errors?: number;
  status?: 'idle' | 'syncing' | 'error' | string;
  error?: string;
}

export interface ProjectKbStatus {
  project_id: string;
  workspace_path: string;
  has_index: boolean;
  indexed_files: number;
  chunks: number;
  last_indexed_at: number | null;
  status: string;
  error: string;
  file_errors: number;
}

export interface Project {
  id: string;
  name: string;
  description: string;
  workspace_path: string;
  created_at: number;
  updated_at: number;
  last_opened_at: number | null;
  scope: ProjectScope;
  kb: ProjectKbMeta;
  kb_status?: ProjectKbStatus;
}

export interface ComparisonConsensus {
  text: string;
  models: string[];
  support: number;
}

export interface ComparisonContradiction {
  claim_a: string;
  model_a: string;
  claim_b: string;
  model_b: string;
  explanation: string;
}

export interface ComparisonResult {
  models: string[];
  consensus: ComparisonConsensus[];
  unique: Record<string, string[]>;
  claim_counts: Record<string, number>;
  contradictions?: ComparisonContradiction[];
}

export interface SocialSentiment {
  label: string;
  score: number;
  positive: number;
  negative: number;
  distribution?: Record<string, number>;
}

export interface SocialPost {
  text: string;
  snippet: string;
  url: string;
  author: string;
  sentiment: SocialSentiment;
}

export interface SocialSignal {
  query: string;
  posts: SocialPost[];
  sentiment: SocialSentiment;
  trends: {
    hashtags: [string, number][];
    cashtags: [string, number][];
    keywords: string[];
  };
  count: number;
  error?: string;
}

export interface TreeNode {
  name: string;
  path: string;
  type: 'file' | 'directory';
  children?: TreeNode[];
}

export interface DirItem {
  name: string;
  path: string;
  type: 'file' | 'directory';
}

export interface GraphNode {
  id: string;
  label: string;
  type: string;
  file_path?: string;
  source_url?: string;
  source_title?: string;
  source_site?: string;
  source_fetched_at?: number | null;
  doc_type?: string;
  doc_year?: number | null;
  degree?: number;
}

export interface GraphEdge {
  source: string;
  target: string;
  relation: string;
}

export interface GraphData {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

/* ── Indexed folder library (the Files tab) ─────────────────────────────── */

export interface DocumentRunError {
  path?: string;
  error?: string;
}

export interface DocumentIndexRun {
  run_id: string;
  root: string;
  source_root?: string;
  status: 'queued' | 'running' | 'paused' | 'completed' | 'failed' | 'cancelled' | string;
  priority?: number;
  total: number;
  processed: number;
  queued?: number;
  indexed: number;
  deleted: number;
  unchanged?: number;
  failed: number;
  phase: string;
  message: string;
  cancel_requested?: boolean;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  job_id?: string;
  error?: string;
  errors?: DocumentRunError[];
  counts?: Record<string, number>;
}

export interface DocumentTypeCount {
  type: string;
  files: number;
  chunks: number;
}

export interface DocumentYearCount {
  year: number;
  files: number;
}

export interface DocumentEntityCount {
  entity: string;
  files: number;
}

export interface DocumentStats {
  root: string;
  files: number;
  chunks: number;
  summaries: number;
  tokens: number;
  pages: number;
  last_indexed: number | null;
  index_ready: boolean;
  index_model: string;
  configured_model: string;
  index_dim: number | null;
  stamp_dim: number | null;
  chunker: number | null;
  configured_chunker: number;
  stale: boolean;
  stale_reason: string;
  index_size: number;
  types: DocumentTypeCount[];
  years: DocumentYearCount[];
  entities: DocumentEntityCount[];
  failed: number;
  last_run: DocumentIndexRun | null;
  retrieval: Record<string, unknown>;
  scope?: string;
  error?: string;
}

export interface DocumentFile {
  path: string;
  name: string;
  extension: string;
  md5: string;
  last_indexed: number | null;
  doc_year: number | null;
  doc_type: string;
  entity: string;
  summary: string;
  has_summary: boolean;
  chunks: number;
  tokens: number;
  pages: number;
  failed: boolean;
}

export interface DocumentFileSection {
  main_section: string;
  title: string;
  chunks: number;
  page_start: number | null;
  page_end: number | null;
}

export interface DocumentFileEntity {
  text: string;
  type: string;
  mentions: number;
}

export interface DocumentFilePreview {
  id: number | null;
  index: number | null;
  type: string;
  section: string;
  subsection: string;
  page: number | null;
  words: number | null;
  tokens: number | null;
  content: string;
  truncated: boolean;
}

export interface DocumentFileDetail {
  path: string;
  name: string;
  md5: string;
  last_indexed: number | null;
  doc_year: number | null;
  doc_type: string;
  entity: string;
  summary: string;
  total_pages: number | null;
  source_id: string;
  source_kind: string;
  source_url: string;
  source_title: string;
  source_site: string;
  source_author: string;
  source_published_at: string;
  source_fetched_at: number | null;
  exists_on_disk: boolean;
  chunks: number;
  sections: DocumentFileSection[];
  entities: DocumentFileEntity[];
  previews: DocumentFilePreview[];
  scope?: string;
  error?: string;
}

export interface DocumentDiagnosticIssue {
  code: string;
  severity: 'info' | 'warn' | 'error' | string;
  message: string;
}

export interface DocumentDiagnostics {
  root?: string;
  issues: DocumentDiagnosticIssue[];
  files?: number;
  chunks?: number;
  summaries?: number;
  missing_files?: string[];
  stamp_model?: string;
  configured_model?: string;
  index_dim?: number | null;
  vector_count?: number | null;
  scope?: string;
  error?: string;
}

export interface DocumentSettings {
  scope?: string;
  root?: string;
  agentic_rag?: 'auto' | 'off' | 'always' | string;
  retrieval_limit?: number;
  retrieval_candidate_depth?: number;
  context_token_budget?: number | null;
  parent_max_tokens?: number;
  mmr_per_file_cap?: number;
  mmr_lambda?: number;
  rerank?: boolean;
  query_rewrite?: boolean;
  parent_retrieval?: boolean;
  mmr?: boolean;
  summary_search?: boolean;
  build_graph?: boolean;
  summarise?: boolean;
  auto_reindex?: boolean;
  error?: string;
}

export interface DocumentSearchHit {
  file_path: string;
  section?: string;
  section_title?: string;
  main_section?: string;
  subsection?: string;
  page?: number | null;
  page_number?: number | null;
  score?: number | null;
  relevance_score?: number | null;
  lane?: string;
  search_type?: string;
  url?: string;
  title?: string;
  content: string;
}

export interface DocumentSearchResult {
  query?: string;
  results: DocumentSearchHit[];
  timings?: Record<string, number>;
  diagnostics?: Record<string, unknown>;
  errors?: string[];
  error?: string;
}

export interface HardwareData {
  gpus?: { name: string; vram_mb: number }[];
  total_ram_mb?: number;
  os_platform?: string;
  serve_engines_available?: string[];
}

export interface ModelItem {
  model_id: string;
  display_name?: string;
  family?: string;
  parameter_size?: string;
  size_gb?: number;
  provider?: string;
}

export interface Recommendation {
  name: string;
  params_b: string;
  file_size_gb: number;
  fit: 'FITS_PERFECTLY' | 'FITS_TIGHT' | 'CPU_FALLBACK' | 'TOO_LARGE';
}

export type ChatMode = 'ask' | 'do' | 'llm';
export type LlmSubMode = 'default' | 'moe' | 'deep_research';

/** One editable sub-topic in a deep-research plan. */
export interface ResearchSubTopic {
  subtopic_id: number;
  title: string;
  research_question: string;
  search_queries: string[];
}

/** One research agent's saved output inside a research project. */
export interface ResearchFinding {
  id: string;
  title: string;
  content: string;
  research_question?: string;
  subtopic_id?: number;
  created_at: number;
}

/** One saved deep-research report. */
export interface ResearchReport {
  id: string;
  query: string;
  report: string;
  created_at: number;
}

/** A single entry in a research project's activity timeline. */
export interface ResearchTimelineEntry {
  at: number;
  type: string;
  text: string;
}

/** Summary row returned by `GET /api/research/projects`. */
export interface ResearchProjectSummary {
  id: string;
  title: string;
  query: string;
  created_at: number;
  updated_at: number;
  source_count: number;
  finding_count: number;
  report_count: number;
}

/** Full research project (sources reuse the citation source shape). */
export interface ResearchProject extends ResearchProjectSummary {
  notes?: string;
  findings: ResearchFinding[];
  sources: CitationSource[];
  reports: ResearchReport[];
  timeline: ResearchTimelineEntry[];
  plan?: ResearchSubTopic[];
  timings?: Record<string, number>;
  usage?: Record<string, Record<string, number>>;
}


export type AppView = 'chat' | 'agents' | 'knowledge' | 'projects' | 'artifacts';

/** Sub-views inside the Agents workspace. Chat is the default surface. */
export type AgentsView = 'hq' | 'chat' | 'profile';

/** Segmented sections inside the Agent HQ surface. */
export type AgentsWorkTab = 'overview' | 'activity' | 'tasks' | 'automations';

/** A browser tab tracked by the shared Playwright session. */
export interface BrowserTab {
  index: number;
  url: string;
  title: string;
  active: boolean;
}

/** A request from an agent to hand the browser to the user. */
export interface BrowserTakeover {
  id: string;
  agent_id: string;
  tab_id: string;
  reason: string;
  status: 'pending' | 'active' | 'completed' | 'cancelled' | 'expired';
  created_at: number;
  finished_at?: number | null;
}

/** Live state of the shared browser session. */
export interface BrowserState {
  open: boolean;
  owner: 'agent' | 'human' | 'pending';
  agent_id: string;
  url: string;
  title: string;
  tabs: BrowserTab[];
  can_go_back?: boolean;
  can_go_forward?: boolean;
  viewport?: { width: number; height: number };
  takeover?: BrowserTakeover | null;
  error?: string | null;
}

/** Channel list/detail shape used by the Agents workspace. */
export interface Channel {
  id: string;
  name: string;
  purpose?: string;
  status: string;
  lead_agent_id?: string;
  member_count?: number;
  members?: { agent_id: string; role?: string; instructions?: string }[];
  messages?: ChannelMessage[];
  tasks?: ChannelTask[];
  created_at?: number;
  updated_at?: number;
}

export interface ChannelMessage {
  id: string;
  seq: number;
  author_kind: string;
  author_id: string;
  text: string;
  task_id?: string;
  kind?: string;
  created_at?: number;
}

export interface ChannelTask {
  id: string;
  owner_agent_id: string;
  status: string;
  request: string;
  result?: string;
}

/** What the Agents Chat surface is currently pointed at. */
export type AgentConversationKind = 'agent' | 'team' | 'channel';

export type AutonomyLevel = 'off' | 'supervised' | 'semi' | 'high';
export type MemoryMode = 'off' | 'private' | 'shared' | 'project';
export type KnowledgeMode = 'all' | 'personal' | 'project';

export interface KnowledgeScope {
  mode: KnowledgeMode;
  primary_field: string;
  extra_fields: string[];
}

export interface AgentDefinition {
  id: string;
  name: string;
  display_name: string;
  created_at: string;
  system_prompt: string;
  model: string;
  temperature: number;
  context_budget: number;
  tools: string[];
  tier_policy: 'tier1' | 'tier1+2' | 'all';
  run_mode: 'on_demand' | 'scheduled' | 'watcher' | 'webhook';
  schedule: string | null;
  watcher_pattern: string | null;
  max_iterations: number;
  write_access: boolean;
  shell_access: boolean;
  enabled: boolean;
  self_critique: boolean;
  skills: string[];
  webhook_token: string;
  // Phase 4 — adaptive reasoning, orchestration, planning & verification.
  reasoning_effort: ReasoningEffort;
  planning_mode: PlanningMode;
  orchestration: OrchestrationMode;
  orchestration_agents: number;
  verify_confidence_threshold: number;
  success_criteria: string;
  // ── Identity / onboarding ───────────────────────────────────────────
  title: string;
  description: string;
  avatar_type?: 'bot' | 'upload';
  avatar_upload?: string;
  avatar_config?: BotAvatarConfig;
  goal: string;
  custom_instructions: string;
  personality_style: string;
  // ── Autonomy / memory / scope ───────────────────────────────────────
  autonomy_level: AutonomyLevel;
  memory_mode: MemoryMode;
  knowledge_scope: KnowledgeScope;
  max_concurrent_runs: number;
  // Legacy field kept for older definitions.
  human_in_loop_threshold?: number;
  schema_version?: number;
  // ── Teams / workspace / reliability ─────────────────────────────────
  always_allow_tools?: string[];
  tool_policies?: Record<string, 'allow' | 'ask' | 'deny'>;
  workspace_dir?: string;
  team_ids?: string[];
  tool_pack?: ToolPack;
  unrestricted_tools?: boolean;
  section_id?: string;
  hidden_at?: string;
  /** Routine created for a legacy agent-level schedule. */
  schedule_routine_id?: string;
  schedule_migrated_at?: string;
  // ── Provider choice (local Ollama or hosted OpenCode) ────────────────
  provider?: string;
  provider_account_id?: string;
  backup_models?: { provider?: string; model?: string }[];
  // ── Computer use (Linux) ─────────────────────────────────────────────
  desktop_access?: boolean;
  desktop_control?: boolean;
  desktop_allowed_apps?: string[];
}

export type ToolPack = 'auto' | 'research' | 'code' | 'data' | 'web' | 'desktop' | 'custom';

export type ReasoningEffort = 'off' | 'auto' | 'minimal' | 'standard' | 'high' | 'max';
export type PlanningMode = 'off' | 'review' | 'auto';
export type OrchestrationMode = 'off' | 'fan_out' | 'arena';

export interface EffortLevel {
  level: Exclude<ReasoningEffort, 'off' | 'auto'>;
  label: string;
  description: string;
  iterations: number;
  context: number;
  tokens: number;
  verify: boolean;
  indicator: string;
}

export interface PlanStep {
  id: number;
  title: string;
  description: string;
  tool: string;
  args: Record<string, unknown>;
  status: string;
  result: string;
  approved: boolean;
}

export interface AgentPlan {
  id: string;
  agent_id: string;
  task: string;
  notes: string;
  created_at: number;
  updated_at: number;
  status: string;
  steps: PlanStep[];
  error?: string;
}

export interface PlanTemplate {
  id: string;
  name: string;
  description: string;
  steps: Partial<PlanStep>[];
}

export interface Goal {
  id: string;
  name: string;
  objective: string;
  success_criteria: string;
  agent_id: string;
  status: 'active' | 'paused' | 'completed' | 'failed';
  progress: number;
  created_at: number;
  updated_at: number;
  deadline: number | null;
  notes: { at: number; text: string }[];
  task_ids: string[];
}

export interface BackgroundTask {
  id: string;
  goal_id: string;
  agent_id: string;
  prompt: string;
  kind: 'once' | 'loop';
  interval_seconds: number;
  next_run: number;
  created_at: number;
  expires_at: number;
  status: 'pending' | 'running' | 'done' | 'failed' | 'cancelled' | 'expired';
  run_count: number;
  last_run: number | null;
  last_status: string;
  last_output: string;
}

export interface GoalNotification {
  id: string;
  kind: string;
  text: string;
  meta: Record<string, unknown>;
  created_at: number;
  read: boolean;
}

export interface SkillCommand {
  command: string;
  skill_id: string;
  name: string;
  description: string;
  category: string;
}

export interface MarketplaceSkill {
  id: string;
  name: string;
  description: string;
  category: string;
  command: string;
  version: string;
  author: string;
  tools: string[];
  instructions: string;
  installed: boolean;
}

export interface VerificationReport {
  task_type: string;
  checklist: string[];
  passed: boolean;
  confidence: number;
  checks: Record<string, string>;
  issues: string[];
  suggestions: string[];
  reasoning: string;
  source: string;
}

export interface SkillMeta {
  id: string;
  name: string;
  description: string;
  category: string;
  tools: string[];
  instructions: string;
  builtin: boolean;
  command?: string;
  compose?: string[];
  version?: string;
  author?: string;
  source?: string;
  enabled?: boolean;
}

export interface AgentActivity {
  agent_id: string;
  name: string;
  run_id: string;
  source: string;
  step: string;
  status: string;
  started_at: number;
  updated_at: number;
}

export interface AgentActivityEvent {
  type: 'start' | 'step' | 'finish';
  kind?: string;
  agent_id: string;
  name: string;
  run_id?: string;
  source?: string;
  status?: string;
  text: string;
  ts: number;
}

export interface AgentActivitySnapshot {
  running: AgentActivity[];
  recent: AgentActivityEvent[];
}

export interface Approval {
  agent_id: string;
  run_id: string;
  tool: string;
  args: unknown;
  confidence: number;
  reasoning: string;
  created_at: number;
  agent_label?: string;
  agent_name?: string;
  agent_avatar?: { type?: string; upload?: string; config?: BotAvatarConfig };
  team_id?: string;
  summary?: string;
  tier?: number;
  risk?: string;
}

/** A question an agent is waiting on mid-run. */
export interface AgentQuestion {
  id: string;
  agent_id: string;
  run_id: string;
  question: string;
  options: string[];
  allow_free_text: boolean;
  status: 'pending' | 'answered' | 'timeout' | 'cancelled';
  created_at: number;
  answer?: string;
  choice?: string;
}

/** A sandboxed HTML visual reply created by `html_render`. */
export interface VisualReply {
  id: string;
  token: string;
  title: string;
  height: number;
  agent_id: string;
  message: string;
  created_at: number;
  url: string;
}

export interface RecentRun extends RunRecord {
  agent_id: string;
  agent_name: string;
  checkpoint_status?: string;
  checkpoint_step?: number;
  resumable?: boolean;
}

export interface SetupTask {
  key: string;
  label: string;
  status: string;
  progress: number | null;
  message: string;
}

export interface AgentChatMessage {
  role: 'user' | 'agent';
  content: string;
  timestamp: number;
}

export interface AgentListItem extends AgentDefinition {
  running: boolean;
  active_runs?: number;
  last_run_status: string | null;
  last_run_at?: number | null;
  unread_count?: number;
}

export interface MemoryEntry {
  timestamp: string;
  type: string;
  content: string;
}

export interface RunRecord {
  run_id: string;
  timestamp: number;
  input: string;
  output: string;
  status: string;
  duration: number;
  usage?: { prompt_tokens: number; completion_tokens: number };
  usage_stages?: Record<string, { prompt_tokens: number; completion_tokens: number }>;
  trace?: AgentReasoningEvent[];
  verification?: VerificationReport;
  effort?: { level?: string; source?: string; score?: number | null; reasoning?: string };
  suggestions?: string[];
  plan?: { label: string; status: string }[];
  model_route?: {
    model: string;
    provider: string;
    reason: string;
    previous?: string;
    unchanged?: boolean;
  };
}

export interface ToolMeta {
  id: string;
  description: string;
  tier: number;
  requires_approval: boolean;
  parameters?: Record<string, unknown>;
}

/**
 * Frozen SSE contract for an agent run (POST /api/agents/{id}/run and the
 * global chat @agent path). `agent:token` frames stream the final answer in
 * chunks; `agent:completed` carries the full output once the run ends.
 */
export type AgentReasoningEvent =
  | { type: 'agent:thought'; text: string; iteration?: number }
  | { type: 'agent:tool_call'; tool: string; args?: unknown }
  | { type: 'agent:tool_result'; tool: string; result?: string }
  | {
      type: 'agent:todo';
      items: { id?: string; label?: string; status?: string }[];
    }
  | { type: 'agent:token'; text?: string; reset?: boolean; stream?: boolean }
  | {
      type: 'agent:question';
      agent_id?: string;
      run_id?: string;
      question_id: string;
      question: string;
      options?: string[];
      allow_free_text?: boolean;
      created_at?: number;
    }
  | {
      type: 'agent:waiting_for_human';
      tool: string;
      args?: unknown;
      confidence?: number;
      threshold?: number;
      reasoning?: string;
    }
  | { type: 'agent:completed'; output: string; status?: string }
  | {
      type: 'agent:effort';
      level: string;
      indicator?: string;
      source?: string;
      score?: number | null;
      reasoning?: string;
      max_iterations?: number;
    }
  | { type: 'agent:plan'; plan_id: string; mode: string; status: string; steps: PlanStep[] }
  | { type: 'agent:verification'; report: VerificationReport; attempt?: number }
  | { type: 'agent:needs_review'; report: VerificationReport }
  | {
      type: 'orchestrator:plan';
      mode: string;
      agents: { agent_id: number; label: string; task: string; tools?: string[] }[];
    }
  | { type: 'orchestrator:agent_start'; agent_id: number; label: string; task?: string }
  | { type: 'orchestrator:agent_step'; agent_id: number; text: string }
  | { type: 'orchestrator:blackboard'; agent_id: number; label: string; output: string }
  | { type: 'orchestrator:agent_complete'; agent_id: number; label: string }
  | { type: 'orchestrator:conflict'; conflicts: unknown[] }
  | { type: 'orchestrator:complete'; output: string; conflicts?: number; mode?: string }
  | { type: 'error'; text: string };

// ─── Phase 1: Kanban Dashboard Types ────────────────────────────────────────

export type KanbanStatus = 'todo' | 'in_progress' | 'pending_approval' | 'completed' | 'failed';
export type KanbanPriority = 'low' | 'medium' | 'high' | 'critical';

export interface KanbanTask {
  id: string;
  agent_id: string;
  agent_name: string;
  title: string;
  description: string;
  prompt: string;
  status: KanbanStatus;
  priority: KanbanPriority;
  created_at: number;
  started_at?: number;
  completed_at?: number;
  duration?: number;
  parent_task_id?: string;
  progress: number;
  output?: string;
  metadata: Record<string, unknown>;
  tags: string[];
  history?: KanbanTaskHistory[];
  /** The agent execution lane linked to this board task, when running. */
  lane?: {
    id: string;
    agent_id?: string;
    status?: string;
    title?: string;
    input?: string;
    result?: string;
    error?: string;
    deliveries?: { id: string; text: string; sender_kind?: string; created_at?: number }[];
  } | null;
}

export interface KanbanTaskHistory {
  id: string;
  task_id: string;
  from_status: KanbanStatus;
  to_status: KanbanStatus;
  timestamp: number;
  actor: 'user' | 'agent' | 'system';
}

export interface KanbanColumn {
  id: KanbanStatus;
  title: string;
  color: string;
  limit?: number;
}



// ─── Teams / routines / queue / overview ───────────────────────────────────

export type TeamMode = 'manager' | 'roundtable' | 'chain';

export interface TeamMember {
  agent_id: string;
  role: string;
  manager: boolean;
  agent?: AgentDefinition | null;
  name?: string;
  enabled?: boolean;
}

export interface TeamAvatar {
  type?: string;
  color?: string;
}

export interface Team {
  id: string;
  name: string;
  display_name: string;
  description: string;
  avatar: TeamAvatar;
  mode: TeamMode;
  manager_agent_id: string | null;
  manager_model: string;
  members: TeamMember[];
  charter: string;
  shared_memory: boolean;
  working_root: string;
  max_concurrency: number;
  created_at: string;
  updated_at: string;
  running?: boolean;
  pending_approvals?: number;
}

export interface TeamMessage {
  id: string;
  team_id: string;
  seq: number;
  author: string;
  role:
    | 'user'
    | 'manager'
    | 'chat'
    | 'handoff'
    | 'result'
    | 'approval'
    | 'system'
    | 'synthesis'
    | string;
  content: string;
  run_id: string | null;
  meta: Record<string, unknown>;
  created_at: number;
}

export interface TeamRun {
  run_id: string;
  timestamp?: number;
  input: string;
  output: string;
  status: string;
  duration?: number;
  usage?: { prompt_tokens: number; completion_tokens: number };
  trace?: AgentReasoningEvent[];
}

export interface TeamNote {
  id: string;
  team_id: string;
  author: string;
  label: string;
  content: string;
  kind: string;
  created_at: number;
}

export interface Routine {
  id: string;
  name: string;
  target_type: 'agent' | 'team';
  target_id: string;
  input: string;
  run_mode: 'manual' | 'scheduled' | 'watcher';
  schedule: string | null;
  watcher_pattern: string | null;
  working_root: string;
  tool_pack: ToolPack;
  source_run_id: string | null;
  enabled: boolean;
  created_at: string;
  last_run_at: number | null;
  last_status: string | null;
  next_run?: number | null;
  runs?: { run_id: string; status: string; at: number }[];
}

export interface QueueItem {
  id: string;
  target_type: 'agent' | 'team';
  target_id: string;
  input: string;
  priority: number;
  status: 'queued' | 'running' | 'paused' | 'done' | 'failed' | 'cancelled';
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  run_id: string | null;
  error: string | null;
}

export type TargetStatus = 'idle' | 'working' | 'waiting' | 'paused' | 'scheduled' | 'error';

export interface OverviewTarget {
  id: string;
  target_type: 'agent' | 'team';
  name: string;
  display_name: string;
  title?: string;
  description?: string;
  avatar_type?: string;
  avatar_upload?: string;
  avatar_config?: BotAvatarConfig;
  status: TargetStatus;
  running: boolean;
  active_runs: number;
  current_step?: string;
  last_run_status?: string | null;
  last_run_at?: number | null;
  pending_approvals: number;
  pending_questions?: number;
  next_run?: number | null;
  member_count?: number;
  members?: TeamMember[];
  enabled?: boolean;
}

export interface OverviewCounts {
  agents: number;
  teams: number;
  working: number;
  waiting: number;
  questions?: number;
  scheduled: number;
}

export interface OverviewRun {
  target_type: 'agent' | 'team';
  target_id: string;
  target_name: string;
  run_id: string;
  status: string;
  timestamp: number;
  input: string;
  output: string;
}

export interface Overview {
  agents: (OverviewTarget & AgentDefinition)[];
  teams: (OverviewTarget & Team)[];
  inbox: Approval[];
  questions?: AgentQuestion[];
  recent: OverviewRun[];
  upcoming: Routine[];
  routines: Routine[];
  counts: OverviewCounts;
}

export interface WorkspaceFile {
  name: string;
  path: string;
  type: 'file' | 'directory';
  size: number;
  modified: number;
  ext: string;
}

export interface TeamEvent {
  type: string;
  [key: string]: unknown;
}
