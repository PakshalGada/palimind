import type { AgentEventV2 } from '../types';

/** One EventSource for the whole Agents section. */
let source: EventSource | null = null;

export type AgentEventSink = (event: AgentEventV2) => void;
export type ConnectionSink = (connected: boolean) => void;

/**
 * Connect to the persisted Agent OS event feed.  The browser sends the last
 * event id automatically after a reconnect, so the server replays what was
 * missed before resuming live delivery.
 */
export function connectAgentEvents(
  onEvent: AgentEventSink,
  onConnection?: ConnectionSink,
): void {
  if (typeof window === 'undefined' || typeof EventSource === 'undefined' || source) return;
  const next = new EventSource('/api/v2/events', { withCredentials: true });
  source = next;
  next.onopen = () => onConnection?.(true);
  next.onerror = () => onConnection?.(false);
  next.onmessage = (message) => {
    try {
      onEvent(JSON.parse(message.data) as AgentEventV2);
    } catch {
      // A malformed frame must not break the stream.
    }
  };
}

export function disconnectAgentEvents(): void {
  source?.close();
  source = null;
}

export function isAgentEventStreamOpen(): boolean {
  return source !== null;
}

/** Event names the UI cares about; kept here so the store stays readable. */
export const AGENT_EVENTS = {
  agentCreated: 'agent.created',
  agentUpdated: 'agent.updated',
  agentArchived: 'agent.archived',
  agentStatus: 'agent.status',
  messageCreated: 'message.created',
  messageDelta: 'message.delta',
  messageReacted: 'message.reacted',
  runStarted: 'run.started',
  runStep: 'run.step',
  runTool: 'run.tool',
  runUsage: 'run.usage',
  runCompleted: 'run.completed',
  runFailed: 'run.failed',
  reviewCreated: 'review.created',
  reviewResolved: 'review.resolved',
  approvalRequested: 'approval.requested',
  approvalResolved: 'approval.resolved',
  questionAsked: 'question.asked',
  questionAnswered: 'question.answered',
  workChanged: 'work.changed',
} as const;
