import { useCallback, useEffect, useMemo } from 'react';
import { Chip, SkeletonList } from '../../../../ui/primitives';
import AgentBotAvatar from '../components/AgentBotAvatar';
import { StatusPill } from '../components/StatusPill';
import AgentChatV2 from './AgentChatV2';
import {
  decideReview,
  ensureConversation,
  setAgentModel,
  useAgentsV2,
} from '../store/agentsStore';

/**
 * One agent, one person, one conversation.
 *
 * There are no section tabs and no thread switcher: the agent's chat thread is
 * stable for its whole life, so memory and files never split across surfaces.
 */
export default function AgentViewV2() {
  const state = useAgentsV2();
  const agent = state.agents.find((item) => item.id === state.route.agentId) ?? null;
  const agentId = agent?.id || '';

  useEffect(() => {
    if (agentId) void ensureConversation(agentId);
  }, [agentId]);

  const onModelChange = useCallback(
    (model: string, provider: string) => {
      if (agentId) void setAgentModel(agentId, model, provider);
    },
    [agentId],
  );
  const modelBinding = useMemo(
    () => ({
      value: agent?.model.model || '',
      provider: agent?.model.provider || 'ollama',
      onChange: onModelChange,
    }),
    [agent?.model.model, agent?.model.provider, onModelChange],
  );

  if (!agent) {
    return (
      <div className="a2-index">
        {!state.loaded ? (
          <div className="a2-index__loading">
            <SkeletonList rows={4} />
          </div>
        ) : (
          <header className="a2-index__head">
            <div>
              <p className="a2-eyebrow">Agents</p>
              <h1 className="a2-title">Agent not found</h1>
              <p className="a2-subtitle">It may have been archived or deleted.</p>
            </div>
          </header>
        )}
      </div>
    );
  }

  const activeThreadId =
    state.activeThread[agent.id] || agent.chat_thread_id || '';
  const pendingReview = state.reviews.find(
    (review) => review.thread_id === activeThreadId && review.status === 'pending',
  );

  return (
    <div className="a2-agent">
      <header className="a2-agent__head">
        <AgentBotAvatar avatar={agent.avatar} status={agent.status} size={40} interactive />
        <div className="a2-agent__id">
          <div className="a2-agent__name-row">
            <h1 className="a2-agent__name">{agent.display_name || agent.name}</h1>
            <StatusPill status={agent.status} />
          </div>
          <p className="a2-agent__role">{agent.role || 'Local teammate'}</p>
        </div>
        <div className="a2-agent__chips">
          <Chip tone="muted">{agent.model.provider} / {agent.model.model || 'default'}</Chip>
          <Chip tone={agent.autonomy === 'act' ? 'accent' : 'muted'}>
            {agent.autonomy === 'act' ? 'Act' : 'Ask'}
          </Chip>
        </div>
      </header>

      <AgentChatV2
        agentId={agent.id}
        agentName={agent.display_name || agent.name}
        ready={agent.readiness.ready}
        messages={activeThreadId ? state.messages[activeThreadId] || [] : []}
        turns={activeThreadId ? state.turns[activeThreadId] || [] : []}
        live={activeThreadId ? state.live[activeThreadId] : undefined}
        review={pendingReview}
        reviewBusy={pendingReview ? Boolean(state.reviewBusy[pendingReview.id]) : false}
        loading={!activeThreadId || Boolean(state.loadingThreads[activeThreadId])}
        model={modelBinding}
        onApprove={(scope, preference, args) =>
          pendingReview && void decideReview(pendingReview.id, 'approve', { scope, preference, args })
        }
        onBlock={() => pendingReview && void decideReview(pendingReview.id, 'block')}
        onAnswer={(answer) =>
          pendingReview && void decideReview(pendingReview.id, 'answer', { answer })
        }
        onChanges={(decision) =>
          pendingReview && void decideReview(pendingReview.id, 'changes', { decision })
        }
      />
    </div>
  );
}
