import { AppIcon } from '../../../ui/AppIcon';
import { Button, EmptyState, SkeletonList } from '../../../ui/primitives';
import { StatusPill } from './components/StatusPill';
import {
  openNewAgent,
  selectAgent,
  useAgentsV2,
} from './store/agentsStore';

const PRESETS = [
  { id: 'research', label: 'Research analyst', copy: 'Reads sources, writes briefs.' },
  { id: 'ops', label: 'Ops assistant', copy: 'Keeps work moving and flagged.' },
  { id: 'engineering', label: 'Engineering partner', copy: 'Works in your codebase.' },
  { id: 'finance', label: 'Finance analyst', copy: 'Reads tables and reconciles.' },
];

export default function AgentIndexV2() {
  const state = useAgentsV2();
  const working = state.agents.filter((agent) => agent.status === 'working').length;
  const needsYou = 0;
  const scheduled = 0;

  return (
    <div className="a2-index">
      <header className="a2-index__head">
        <div>
          <p className="a2-eyebrow">Control room</p>
          <h1 className="a2-title">Agents</h1>
          <p className="a2-subtitle">Local teammates that own work, on your machine.</p>
        </div>
        <Button variant="primary" onClick={() => openNewAgent()}>
          <AppIcon name="plus" size={14} />
          New agent
        </Button>
      </header>

      <div className="a2-strip" role="status" aria-label="Agent status">
        <span><b>{state.agents.length}</b> agents</span>
        <span><b>{working}</b> working</span>
        <span><b>{needsYou}</b> need you</span>
        <span><b>{scheduled}</b> scheduled</span>
        <span className={`a2-strip__wire${state.connected ? ' is-on' : ''}`}>
          {state.connected ? 'Live' : 'Reconnecting'}
        </span>
      </div>

      {state.error && <div className="a2-banner a2-banner--error">{state.error}</div>}

      {state.loading && !state.loaded ? (
        <div className="a2-index__loading">
          <SkeletonList rows={3} />
        </div>
      ) : state.agents.length === 0 ? (
        <EmptyState
          glyph={<AppIcon name="users" size={22} />}
          title="Hire your first teammate"
          description="Pick a role or start blank. Your agent runs locally, uses your tools, and asks before it acts."
          action={<Button variant="primary" onClick={() => openNewAgent()}>New agent</Button>}
        >
          <div className="a2-presets">
            {PRESETS.map((preset) => (
              <button
                key={preset.id}
                type="button"
                className="a2-preset"
                onClick={() => openNewAgent(preset.id)}
              >
                <span className="a2-preset__label">{preset.label}</span>
                <span className="a2-preset__copy">{preset.copy}</span>
              </button>
            ))}
          </div>
        </EmptyState>
      ) : (
        <div className="a2-grid">
          {state.agents.map((agent) => (
            <button
              key={agent.id}
              type="button"
              className="a2-card"
              onClick={() => void selectAgent(agent.id)}
            >
              <span className="a2-card__top">
                <span className="a2-card__name">{agent.display_name || agent.name}</span>
                <StatusPill status={agent.status} />
              </span>
              <span className="a2-card__role">{agent.role || 'Local teammate'}</span>
              <span className="a2-card__line">
                {agent.current_task?.title ||
                  agent.description ||
                  (agent.readiness.ready ? 'Ready for work.' : 'Setup needed.')}
              </span>
              <span className="a2-card__foot">
                <span className="a2-mono">{agent.model.provider} / {agent.model.model || 'default'}</span>
                <span className="a2-mono">{agent.autonomy === 'act' ? 'act' : 'ask'}</span>
              </span>
              {!agent.readiness.ready && (
                <span className="a2-card__warn">{agent.readiness.issues[0]}</span>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
