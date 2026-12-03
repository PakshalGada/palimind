import { useEffect, useState } from 'react';
import { Play } from 'lucide-react';
import { api } from '../../api';
import { useApp } from '../../AppContext';
import { Button, Field, Modal, TextArea } from '../../ui/primitives';
import type { AgentListItem } from '../../types';

/**
 * A manual run needs an intent. The old quick-run action posted the literal
 * "Run your task.", which made agents answer a generic prompt. This dialog
 * asks once, prefilled from the agent's goal, and then starts the run.
 */
export default function RunNowDialog({
  agent,
  onClose,
}: {
  agent: AgentListItem | null;
  onClose: () => void;
}) {
  const { addToast, refreshOverview } = useApp();
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!agent) return;
    setInput(
      (agent.goal || agent.success_criteria || '').trim(),
    );
    setBusy(false);
  }, [agent]);

  if (!agent) return null;

  const start = async () => {
    const text = input.trim();
    if (!text) {
      addToast('Tell the agent what to do first.', { tone: 'warning' });
      return;
    }
    setBusy(true);
    try {
      const res = await api.agents.runNow(agent.id, text);
      if (res.error) {
        addToast(res.error, { tone: 'error' });
        return;
      }
      addToast('Run started', { tone: 'success' });
      window.dispatchEvent(new CustomEvent('palimind:agents-changed'));
      void refreshOverview();
      onClose();
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not start the run', { tone: 'error' });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open
      onClose={busy ? () => undefined : onClose}
      title={`Run ${agent.display_name || agent.name}`}
      subtitle="This starts a background run. Results appear in the agent's chat and Inbox."
      width={560}
      footer={
        <div className="ag-modal-foot">
          <Button size="sm" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" onClick={() => void start()} disabled={busy}>
            <Play size={13} /> {busy ? 'Starting…' : 'Start run'}
          </Button>
        </div>
      }
    >
      <div className="ag-modal-form">
        <Field
          label="What should it do?"
          hint="The agent gets this prompt and its normal instructions, tools and memory."
        >
          <TextArea
            rows={5}
            autoFocus
            value={input}
            onChange={(event) => setInput(event.target.value)}
            placeholder="Review what changed since yesterday and flag anything that needs my attention."
            onKeyDown={(event) => {
              if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
                event.preventDefault();
                void start();
              }
            }}
          />
        </Field>
      </div>
    </Modal>
  );
}
