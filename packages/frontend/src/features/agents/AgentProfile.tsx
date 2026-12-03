import { useApp } from '../../AppContext';
import { EmptyState } from '../../ui/primitives';
import Inspector from './Inspector';
import { useAgentRoster } from './hooks/useAgentRoster';
import './agents.css';

/**
 * Full-page agent settings. The profile is the same editor the old modal
 * used, but it owns the main surface so the sidebar and chat stay reachable.
 */
export default function AgentProfile({ agentId }: { agentId: string | null }) {
  const { setAgentsView, setSelectedAgentId, addToast } = useApp();
  const { allAgents, refresh } = useAgentRoster();
  const agent = agentId ? allAgents.find((item) => item.id === agentId) ?? null : null;

  if (!agent) {
    return (
      <div className="ag-profile-empty">
        <EmptyState
          title="Agent not found"
          description="The agent was removed or is no longer available."
          action={
            <button
              type="button"
              className="ui-btn"
              onClick={() => {
                setSelectedAgentId(null);
                setAgentsView('hq');
              }}
            >
              Back to Agent HQ
            </button>
          }
        />
      </div>
    );
  }

  return (
    <div className="ag-profile">
      <Inspector
        agent={agent}
        variant="page"
        onSaved={() => void refresh()}
        onDeleted={() => {
          setSelectedAgentId(null);
          setAgentsView('hq');
          void refresh();
          addToast('Agent deleted', { tone: 'success' });
        }}
        onClose={() => setAgentsView('chat')}
      />
    </div>
  );
}
