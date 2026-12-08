import { AppIcon } from '../../../ui/AppIcon';
import { Button, EmptyState, SkeletonList } from '../../../ui/primitives';
import { openNewAgent, useAgentsV2 } from './store/agentsStore';
import { AGENT_PRESETS } from './presets';

/**
 * Empty state for a fresh Agent OS.
 *
 * With agents present, `AgentsShellV2` opens the last conversation, so this
 * surface is only a short loading fallback and the "hire your first agent"
 * screen when the roster is empty.
 */
export default function AgentIndexV2() {
  const state = useAgentsV2();

  if (!state.loaded && state.loading) {
    return (
      <div className="a2-index">
        <div className="a2-index__loading">
          <SkeletonList rows={4} />
        </div>
      </div>
    );
  }

  if (state.agents.length > 0) {
    return (
      <div className="a2-index">
        <div className="a2-index__loading">
          <SkeletonList rows={2} />
        </div>
      </div>
    );
  }

  return (
    <div className="a2-index">
      <header className="a2-index__head">
        <div>
          <p className="a2-eyebrow">Agents</p>
          <h1 className="a2-title">Hire your first teammate</h1>
          <p className="a2-subtitle">
            One agent is one ongoing conversation. It keeps its own memory and files,
            and runs locally with your tools.
          </p>
        </div>
        <Button variant="primary" onClick={() => openNewAgent()}>
          <AppIcon name="plus" size={14} />
          New agent
        </Button>
      </header>

      {state.error && <div className="a2-banner a2-banner--error">{state.error}</div>}

      <EmptyState
        glyph={<AppIcon name="users" size={22} />}
        title="Start with someone good"
        description="Pick a role or start blank. Every starter has a real charter, the right tools, and asks before it acts."
        action={<Button variant="primary" onClick={() => openNewAgent()}>New agent</Button>}
      >
        <div className="a2-presets">
          {AGENT_PRESETS.map((preset) => (
            <button
              key={preset.id}
              type="button"
              className="a2-preset"
              onClick={() => openNewAgent(preset.id)}
            >
              <span className="a2-preset__label">
                {preset.name} · {preset.role}
              </span>
              <span className="a2-preset__copy">{preset.copy}</span>
            </button>
          ))}
        </div>
      </EmptyState>
    </div>
  );
}
