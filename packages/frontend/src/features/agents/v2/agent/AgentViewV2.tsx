import { useEffect } from 'react';
import { AppIcon } from '../../../../ui/AppIcon';
import { Button, Chip, IconButton } from '../../../../ui/primitives';
import AgentBotAvatar from '../components/AgentBotAvatar';
import { StatusPill } from '../components/StatusPill';
import AgentChatV2 from './AgentChatV2';
import AgentHomeV2 from './AgentHomeV2';
import WorkSurfaceV2 from '../work/WorkSurfaceV2';
import AgentSettingsV2 from '../settings/AgentSettingsV2';
import DeskSurfaceV2 from '../desk/DeskSurfaceV2';
import FilesSurfaceV2 from '../files/FilesSurfaceV2';
import {
  decideReview,
  loadThreads,
  newThread,
  openIndex,
  refreshAgentHome,
  refreshDesk,
  refreshSettings,
  refreshTeach,
  setAgentTab,
  useAgentsV2,
} from '../store/agentsStore';

export default function AgentViewV2() {
  const state = useAgentsV2();
  const agent = state.agents.find((item) => item.id === state.route.agentId) ?? null;
  const tab = state.route.tab;

  useEffect(() => {
    if (!agent) return;
    if (!state.threads[agent.id]) void loadThreads(agent.id);
    if (!state.homes[agent.id]) void refreshAgentHome(agent.id);
    if (tab === 'settings' && !state.settings[agent.id]) void refreshSettings(agent.id);
    if (tab === 'desk') {
      void refreshDesk(agent.id);
      void refreshTeach(agent.id);
    }
    if (tab === 'files') void refreshDesk(agent.id);
  }, [agent, tab, state.threads, state.homes, state.settings]);

  if (!agent) {
    return (
      <div className="a2-index">
        <header className="a2-index__head">
          <div>
            <p className="a2-eyebrow">Agents</p>
            <h1 className="a2-title">Agent not found</h1>
            <p className="a2-subtitle">It may have been archived or deleted.</p>
          </div>
          <Button onClick={openIndex}>
            <AppIcon name="arrow-left" size={14} />
            Control room
          </Button>
        </header>
      </div>
    );
  }

  const threads = state.threads[agent.id] || [];
  const activeThreadId = state.activeThread[agent.id] || '';
  const pendingReview = state.reviews.find(
    (review) => review.thread_id === activeThreadId && review.status === 'pending',
  );

  return (
    <div className="a2-agent">
      <header className="a2-agent__head">
        <IconButton label="Back to agents" onClick={openIndex}>
          <AppIcon name="arrow-left" size={16} />
        </IconButton>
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
        {tab === 'chat' ? (
          <Button size="sm" onClick={() => void newThread(agent.id)}>
            <AppIcon name="plus" size={13} />
            New thread
          </Button>
        ) : tab === 'home' ? (
          <Button size="sm" variant="primary" onClick={() => setAgentTab(agent.id, 'chat')}>
            <AppIcon name="chat" size={13} />
            Give work
          </Button>
        ) : null}
      </header>

      <nav className="a2-tabs" aria-label="Agent sections">
        <button
          type="button"
          className={`a2-tab${tab === 'home' ? ' is-active' : ''}`}
          onClick={() => setAgentTab(agent.id, 'home')}
        >
          Home
        </button>
        <button
          type="button"
          className={`a2-tab${tab === 'chat' ? ' is-active' : ''}`}
          onClick={() => setAgentTab(agent.id, 'chat')}
        >
          Chat
        </button>
        <button
          type="button"
          className={`a2-tab${tab === 'work' ? ' is-active' : ''}`}
          onClick={() => setAgentTab(agent.id, 'work')}
        >
          Work
        </button>
        <button
          type="button"
          className={`a2-tab${tab === 'desk' ? ' is-active' : ''}`}
          onClick={() => setAgentTab(agent.id, 'desk')}
        >
          Desk
        </button>
        <button
          type="button"
          className={`a2-tab${tab === 'files' ? ' is-active' : ''}`}
          onClick={() => setAgentTab(agent.id, 'files')}
        >
          Files
        </button>
        <button
          type="button"
          className={`a2-tab${tab === 'settings' ? ' is-active' : ''}`}
          onClick={() => setAgentTab(agent.id, 'settings')}
        >
          Settings
        </button>
      </nav>

      {!agent.readiness.ready && (
        <div className="a2-banner a2-banner--warn">
          <strong>Setup needed.</strong> {agent.readiness.issues.join(' ')}
        </div>
      )}

      {tab === 'chat' ? (
        <AgentChatV2
          agentId={agent.id}
          agentName={agent.display_name || agent.name}
          ready={agent.readiness.ready}
          threads={threads}
          activeThreadId={activeThreadId}
          messages={activeThreadId ? state.messages[activeThreadId] || [] : []}
          turns={activeThreadId ? state.turns[activeThreadId] || [] : []}
          live={activeThreadId ? state.live[activeThreadId] : undefined}
          review={pendingReview}
          reviewBusy={pendingReview ? Boolean(state.reviewBusy[pendingReview.id]) : false}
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
          onNewThread={() => void newThread(agent.id)}
        />
      ) : tab === 'work' ? (
        <WorkSurfaceV2 agentId={agent.id} />
      ) : tab === 'desk' ? (
        <DeskSurfaceV2 agentId={agent.id} />
      ) : tab === 'files' ? (
        <FilesSurfaceV2 agentId={agent.id} />
      ) : tab === 'settings' ? (
        <AgentSettingsV2
          agentId={agent.id}
          settings={state.settings[agent.id] || null}
          loading={Boolean(state.settingsLoading[agent.id])}
        />
      ) : (
        <AgentHomeV2
          agentId={agent.id}
          home={state.homes[agent.id] || null}
          loading={Boolean(state.homeLoading[agent.id])}
        />
      )}
    </div>
  );
}
