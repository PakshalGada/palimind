import { useEffect, useState } from 'react';
import { useApp } from '../../AppContext';
import { useCommandHandler } from '../../commands/useCommand';
import AgentWizard from './AgentWizard';
import './agents.css';
import './AgentManager.css';

/**
 * Global host for the agent creation wizard. Settings now live in the
 * full-page AgentProfile inside the Agents workspace.
 */
export default function AgentManager() {
  const { setSelectedAgentId, selectedAgentId, addToast, setActiveView, setAgentsView } = useApp();
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    const onNew = () => setCreating(true);
    const onProfile = (e: Event) => {
      const detail = (e as CustomEvent).detail as { agentId?: string } | undefined;
      if (!detail?.agentId) return;
      setActiveView('agents');
      setSelectedAgentId(detail.agentId);
      setAgentsView('profile');
    };
    window.addEventListener('palimind:new-agent', onNew);
    window.addEventListener('palimind:open-agent-profile', onProfile);
    return () => {
      window.removeEventListener('palimind:new-agent', onNew);
      window.removeEventListener('palimind:open-agent-profile', onProfile);
    };
  }, [setActiveView, setSelectedAgentId, setAgentsView]);

  useCommandHandler('agents.manage-memory', () => {
    if (!selectedAgentId) {
      addToast('Select an agent to manage its memory.');
      return;
    }
    setActiveView('agents');
    setAgentsView('profile');
  });

  return (
    <AgentWizard
      open={creating}
      onClose={() => setCreating(false)}
      onCreated={(id) => {
        setCreating(false);
        setActiveView('agents');
        setAgentsView('chat');
        if (id) setSelectedAgentId(id);
        addToast('Agent created');
        window.dispatchEvent(new CustomEvent('palimind:agents-changed'));
      }}
    />
  );
}
