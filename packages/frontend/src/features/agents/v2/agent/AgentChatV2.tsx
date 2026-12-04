import { useEffect, useRef, useState } from 'react';
import { AppIcon } from '../../../../ui/AppIcon';
import { Button, Select, TextArea } from '../../../../ui/primitives';
import { StatusMark } from '../../../../ui/StatusMark';
import ReviewCard from '../components/ReviewCard';
import { openThread, sendMessage, stopRun, toggleReaction } from '../store/agentsStore';
import type { LiveRunV2, MessageV2, ReviewV2, ThreadV2, TurnTraceV2 } from '../types';

function visualsOf(message: MessageV2): { url: string; title: string; height: number }[] {
  return message.attachments.flatMap((item) => {
    if (item.kind !== 'visual' || typeof item.url !== 'string') return [];
    return [{
      url: item.url,
      title: typeof item.title === 'string' ? item.title : 'Visual reply',
      height: typeof item.height === 'number' ? item.height : 600,
    }];
  });
}

function formatDuration(ms: number): string {
  if (!ms) return '0s';
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)}s`;
}

function formatMemory(kb: number): string {
  if (!kb) return '0MB';
  return kb >= 1024 ? `${(kb / 1024).toFixed(1)}MB` : `${kb}KB`;
}

const TRACE_KIND: Record<string, string> = {
  thought: 'Thinking',
  tool: 'Tool',
  memory: 'Memory',
  skill: 'Skill',
  waiting: 'Waiting',
  step: 'Step',
};

function TraceBlock({ trace }: { trace?: TurnTraceV2 }) {
  if (!trace || !trace.items.length) return null;
  return (
    <details className="a2-trace">
      <summary>
        <span>{trace.items.length} steps</span>
        <span className="a2-trace__meta">
          {formatDuration(trace.duration_ms)}
          {trace.usage.completion_tokens
            ? ` · ${trace.usage.prompt_tokens + trace.usage.completion_tokens} tok`
            : ''}
          {trace.usage.estimated_cost_usd
            ? ` · $${trace.usage.estimated_cost_usd.toFixed(4)}`
            : ''}
          {trace.usage.cpu_ms ? ` · ${formatDuration(trace.usage.cpu_ms)} CPU` : ''}
          {trace.usage.peak_memory_kb
            ? ` · ${formatMemory(trace.usage.peak_memory_kb)}`
            : ''}
        </span>
      </summary>
      <ol className="a2-trace__items">
        {trace.items.map((item) => (
          <li key={`${trace.run_id}-${item.index}`} className={`a2-trace__item a2-trace__item--${item.kind}`}>
            <span className="a2-trace__kind">{TRACE_KIND[item.kind] || item.kind}</span>
            <span className="a2-trace__label">{item.label}</span>
            {item.duration_ms > 0 && (
              <span className="a2-trace__duration">{formatDuration(item.duration_ms)}</span>
            )}
            {item.status === 'error' && item.error && (
              <span className="a2-trace__error">{item.error}</span>
            )}
          </li>
        ))}
      </ol>
    </details>
  );
}

const REACTION_PALETTE = ['👍', '🎉', '✅', '👀'];

function ReactionBar({ message }: { message: MessageV2 }) {
  const groups = new Map<string, { count: number; actors: string[]; mine: boolean }>();
  for (const reaction of message.reactions || []) {
    const emoji = String(reaction.emoji || '');
    if (!emoji) continue;
    const group = groups.get(emoji) || { count: 0, actors: [], mine: false };
    group.count += 1;
    group.actors.push(String(reaction.actor_id || reaction.actor_kind || 'someone'));
    if (reaction.actor_kind === 'user' && reaction.actor_id === 'local-user') {
      group.mine = true;
    }
    groups.set(emoji, group);
  }
  return (
    <div className="a2-reactions">
      {[...groups.entries()].map(([emoji, group]) => (
        <button
          key={emoji}
          type="button"
          className={`a2-reaction${group.mine ? ' a2-reaction--mine' : ''}`}
          title={group.actors.join(', ')}
          aria-pressed={group.mine}
          onClick={() => void toggleReaction(message.thread_id, message.id, emoji)}
        >
          <span>{emoji}</span>
          <span className="a2-reaction__count">{group.count}</span>
        </button>
      ))}
      <details className="a2-reaction-add">
        <summary aria-label="Add reaction">+</summary>
        <div className="a2-reaction-palette">
          {REACTION_PALETTE.map((emoji) => (
            <button
              key={emoji}
              type="button"
              onClick={() => void toggleReaction(message.thread_id, message.id, emoji)}
            >
              {emoji}
            </button>
          ))}
        </div>
      </details>
    </div>
  );
}

const SUGGESTIONS = [
  'Summarize what is in my workspace.',
  'Draft a short plan for today.',
  'What are you working on?',
];

export default function AgentChatV2({
  agentId,
  agentName,
  ready,
  threads,
  activeThreadId,
  messages,
  turns,
  live,
  review,
  reviewBusy,
  onApprove,
  onBlock,
  onAnswer,
  onChanges,
  onNewThread,
}: {
  agentId: string;
  agentName: string;
  ready: boolean;
  threads: ThreadV2[];
  activeThreadId: string;
  messages: MessageV2[];
  turns: TurnTraceV2[];
  live: LiveRunV2 | undefined;
  review?: ReviewV2;
  reviewBusy?: boolean;
  onApprove: (scope: string, preference?: string, args?: Record<string, unknown>) => void;
  onBlock: () => void;
  onAnswer: (answer: string) => void;
  onChanges: (decision: string) => void;
  onNewThread: () => void;
}) {
  const [draft, setDraft] = useState('');
  const endRef = useRef<HTMLDivElement>(null);
  const active = live?.status === 'working' || live?.status === 'waiting';
  const waiting = live?.status === 'waiting' || Boolean(review);
  const shownMessages = messages.filter((message) => message.role !== 'tool');

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: 'end' });
  }, [shownMessages.length, live?.text, live?.steps.length, review?.id]);

  const send = (text: string) => {
    const body = text.trim();
    if (!body || active || waiting || !ready) return;
    setDraft('');
    void sendMessage(agentId, body);
  };

  return (
    <div className="a2-chat">
      <div className="a2-chat__bar">
        <Select
          aria-label="Conversation"
          value={activeThreadId}
          onChange={(event) => void openThread(agentId, event.target.value)}
        >
          {threads.length === 0 && <option value="">New conversation</option>}
          {threads.map((thread) => (
            <option key={thread.id} value={thread.id}>
              {thread.title || 'Untitled conversation'}
            </option>
          ))}
        </Select>
        <span className="a2-chat__model">
          {waiting ? 'needs you' : active ? 'working' : ready ? 'ready' : 'setup needed'}
        </span>
        <Button size="sm" variant="ghost" onClick={onNewThread}>
          <AppIcon name="plus" size={13} />
          New
        </Button>
      </div>

      <div className="a2-chat__log" role="log" aria-live="polite" aria-label={`Chat with ${agentName}`}>
        {shownMessages.length === 0 && !active && (
          <div className="a2-chat__intro">
            <p className="a2-eyebrow">New conversation</p>
            <h2 className="a2-chat__title">Give {agentName} some work.</h2>
            <p className="a2-subtitle">
              Ask a question or describe the outcome you want. Work history and evidence stay in
              PaliMind, not in a chat log.
            </p>
            <div className="a2-suggestions">
              {SUGGESTIONS.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  className="a2-suggestion"
                  disabled={!ready}
                  onClick={() => send(suggestion)}
                >
                  {suggestion}
                </button>
              ))}
            </div>
          </div>
        )}

        {shownMessages.map((message) => {
          const assistantIndex = shownMessages
            .filter((item) => item.role === 'assistant')
            .findIndex((item) => item.id === message.id);
          const trace =
            message.role === 'assistant'
              ? turns.find((turn) => turn.output === message.content) ||
                (assistantIndex >= 0 ? turns[assistantIndex] : undefined)
              : undefined;
          return (
            <article key={message.id} className={`a2-msg a2-msg--${message.role}`}>
              <div className="a2-msg__meta">
                <span>{message.role === 'user' ? 'You' : agentName}</span>
                <time dateTime={message.created_at}>
                  {new Date(message.created_at).toLocaleTimeString([], {
                    hour: '2-digit',
                    minute: '2-digit',
                  })}
                </time>
              </div>
              <div className="a2-msg__body">{message.content}</div>
              {visualsOf(message).map((visual) => (
                <figure className="a2-visual" key={visual.url}>
                  <iframe
                    className="a2-visual__frame"
                    title={visual.title}
                    src={visual.url}
                    sandbox="allow-scripts allow-forms"
                    style={{ height: `${Math.max(120, Math.min(visual.height, 1200))}px` }}
                  />
                  <figcaption>{visual.title}</figcaption>
                </figure>
              ))}
              <TraceBlock trace={trace} />
              <ReactionBar message={message} />
            </article>
          );
        })}

        {live && (active || live.status === 'failed') && (
          <article className="a2-msg a2-msg--assistant a2-msg--live">
            <div className="a2-msg__meta">
              <span>{agentName}</span>
              <span className="a2-live__state">
                <StatusMark
                  status={live.status === 'failed' ? 'error' : live.status === 'waiting' ? 'waiting' : 'working'}
                  size={12}
                />
                {live.status === 'failed' ? 'Stopped' : live.status === 'waiting' ? 'Waiting for you' : 'Working'}
              </span>
            </div>
            {live.steps.length > 0 && (
              <ul className="a2-steps">
                {live.steps.map((step) => (
                  <li key={step.id} className={`a2-step a2-step--${step.status}`}>
                    <StatusMark status={step.status === 'ok' ? 'done' : step.status} size={12} />
                    <span className="a2-step__name">{step.tool}</span>
                    {step.detail && <span className="a2-step__detail">{step.detail}</span>}
                  </li>
                ))}
              </ul>
            )}
            {live.text && <div className="a2-msg__body">{live.text}</div>}
            {live.error && <div className="a2-msg__error">{live.error}</div>}
          </article>
        )}
        {review && (
          <div className="a2-chat__review">
            <ReviewCard
              compact
              review={review}
              busy={reviewBusy}
              onApprove={onApprove}
              onBlock={onBlock}
              onAnswer={onAnswer}
              onChanges={onChanges}
            />
          </div>
        )}
        <div ref={endRef} />
      </div>

      <div className="a2-composer">
        <TextArea
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault();
              send(draft);
            }
          }}
          rows={3}
          placeholder={
            ready
              ? waiting
                ? 'Answer the request above to continue…'
                : `Message ${agentName}…  Enter to send, Shift+Enter for a new line`
              : 'Fix the setup issue above to start working.'
          }
          disabled={!ready}
          aria-label={`Message ${agentName}`}
        />
        <div className="a2-composer__foot">
          <span className="a2-composer__hint">
            {live?.runId ? `run ${live.runId.slice(0, 14)}` : 'local'}
          </span>
          <div className="a2-composer__actions">
            {active && (
              <Button variant="ghost" size="sm" onClick={() => void stopRun(agentId)}>
                <AppIcon name="stop" size={13} />
                Stop
              </Button>
            )}
            <Button
              variant="primary"
              size="sm"
              onClick={() => send(draft)}
              disabled={!draft.trim() || active || waiting || !ready}
            >
              <AppIcon name="send" size={13} />
              Send
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
