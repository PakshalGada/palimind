import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useApp } from '../../../../AppContext';
import { api } from '../../../../api';
import { fileToBase64 } from '../../../../utils/capture';
import { AppIcon } from '../../../../ui/AppIcon';
import { SkeletonList } from '../../../../ui/primitives';
import { StatusMark } from '../../../../ui/StatusMark';
import InputArea from '../../../../app/chat/InputArea';
import MessageContent from '../../../../app/chat/MessageContent';
import ReviewCard from '../components/ReviewCard';
import { sendMessage, stopRun, toggleReaction } from '../store/agentsStore';
import type { LiveRunV2, MessageV2, ReviewV2, TurnTraceV2 } from '../types';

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

function filesOf(message: MessageV2): { name: string; kind: string }[] {
  return message.attachments.flatMap((item) => {
    const name = typeof item.name === 'string' ? item.name : '';
    if (!name || item.kind === 'visual') return [];
    return [{ name, kind: typeof item.kind === 'string' ? item.kind : 'file' }];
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

/** v2 agents delegate by tool call, not @mentions; keep the picker empty. */
const NO_MENTIONS: never[] = [];

const SUGGESTIONS = [
  'Summarize what is in my workspace.',
  'Draft a short plan for today.',
  'What are you working on?',
];

export default function AgentChatV2({
  agentId,
  agentName,
  ready,
  messages,
  turns,
  live,
  review,
  reviewBusy,
  model,
  loading = false,
  onApprove,
  onBlock,
  onAnswer,
  onChanges,
}: {
  agentId: string;
  agentName: string;
  ready: boolean;
  messages: MessageV2[];
  turns: TurnTraceV2[];
  live: LiveRunV2 | undefined;
  review?: ReviewV2;
  reviewBusy?: boolean;
  loading?: boolean;
  model: {
    value: string;
    provider: string;
    onChange: (model: string, provider: string) => void;
  };
  onApprove: (scope: string, preference?: string, args?: Record<string, unknown>) => void;
  onBlock: () => void;
  onAnswer: (answer: string) => void;
  onChanges: (decision: string) => void;
}) {
  const { addToast } = useApp();
  const endRef = useRef<HTMLDivElement>(null);
  const [uploading, setUploading] = useState(false);
  const active = live?.status === 'working';
  const waiting = live?.status === 'waiting' || Boolean(review);
  const shownMessages = messages.filter((message) => message.role !== 'tool');

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: 'end' });
  }, [shownMessages.length, live?.text, live?.steps.length, review?.id]);

  const send = useCallback(
    async (text: string, files: File[] = []) => {
      const body = text.trim();
      if (!body || active || waiting || !ready) return;
      let attachments: Record<string, unknown>[] = [];
      if (files.length > 0) {
        setUploading(true);
        try {
          const uploaded: (Record<string, unknown> | null)[] = await Promise.all(
            files.map(async (file) => {
              try {
                const data = await fileToBase64(file);
                const result = await api.uploads.create(
                  file.name,
                  file.type || 'application/octet-stream',
                  data,
                );
                if (result.error || !result.upload) {
                  addToast(`${file.name}: ${result.error || 'upload failed'}`, {
                    tone: 'error',
                  });
                  return null;
                }
                return {
                  id: result.upload.id,
                  name: result.upload.name,
                  mime: result.upload.mime,
                  size: result.upload.size,
                  kind: result.upload.kind,
                };
              } catch (error) {
                addToast(
                  `${file.name}: ${error instanceof Error ? error.message : 'upload failed'}`,
                  { tone: 'error' },
                );
                return null;
              }
            }),
          );
          attachments = uploaded.filter(
            (item): item is Record<string, unknown> => item !== null,
          );
        } finally {
          setUploading(false);
        }
      }
      await sendMessage(agentId, body, attachments);
    },
    [active, addToast, agentId, ready, waiting],
  );

  const onLocalSend = useCallback(
    (text: string, files: File[]) => send(text, files),
    [send],
  );
  const onStop = useCallback(() => {
    void stopRun(agentId);
  }, [agentId]);
  const modelBinding = useMemo(
    () => ({
      value: model.value,
      provider: model.provider,
      onChange: model.onChange,
    }),
    [model.value, model.provider, model.onChange],
  );

  return (
    <div className="a2-chat">
      {!ready && (
        <div className="a2-banner a2-banner--warn">
          <strong>Setup needed.</strong> Choose a model for this agent to start chatting.
        </div>
      )}
      <div className="a2-chat__log" role="log" aria-live="polite" aria-label={`Chat with ${agentName}`}>
        {loading && shownMessages.length === 0 && !active && (
          <div className="a2-chat__intro">
            <SkeletonList rows={3} />
          </div>
        )}
        {!loading && shownMessages.length === 0 && !active && (
          <div className="a2-chat__intro">
            <p className="a2-eyebrow">Conversation</p>
            <h2 className="a2-chat__title">Chat with {agentName}.</h2>
            <p className="a2-subtitle">
              Ask a question or describe the outcome you want. This is one continuous
              conversation with its own memory and files.
            </p>
            <div className="a2-suggestions">
              {SUGGESTIONS.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  className="a2-suggestion"
                  disabled={!ready}
                  onClick={() => void send(suggestion)}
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
          const files = filesOf(message);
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
              <MessageContent
                content={message.content}
                commandChip={message.role === 'user'}
                streaming={message.role === 'assistant' && message === shownMessages[shownMessages.length - 1] && active}
              />
              {files.length > 0 && (
                <ul className="a2-msg__files">
                  {files.map((file, index) => (
                    <li key={`${file.name}-${index}`}>
                      <AppIcon name="document" size={13} />
                      <span>{file.name}</span>
                    </li>
                  ))}
                </ul>
              )}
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
            {live.text && <MessageContent content={live.text} streaming />}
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

      <InputArea
        onLocalSend={onLocalSend}
        placeholder={
          waiting ? 'Answer the request above to continue…' : `Message ${agentName}…`
        }
        disabled={!ready || waiting || uploading}
        busy={active}
        onStop={onStop}
        agentModel={modelBinding}
        mentionAgents={NO_MENTIONS}
      />
    </div>
  );
}
