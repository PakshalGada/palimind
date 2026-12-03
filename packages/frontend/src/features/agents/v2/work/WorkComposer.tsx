import { useMemo, useState } from 'react';
import { AppIcon } from '../../../../ui/AppIcon';
import { Button, Select, TextArea } from '../../../../ui/primitives';
import {
  createGoal,
  createTask,
  selectAgent,
  sendMessage,
  useAgentsV2,
} from '../store/agentsStore';
import type { ComposerModeV2 } from '../types';

const MODES: { id: ComposerModeV2; label: string }[] = [
  { id: 'task', label: 'Task' },
  { id: 'goal', label: 'Goal' },
  { id: 'message', label: 'Message' },
];

function splitText(text: string): { title: string; body: string } {
  const lines = text.trim().split('\n');
  const title = (lines[0] || '').trim();
  const body = lines.slice(1).join('\n').trim();
  return { title, body };
}

export default function WorkComposer({
  agentId = '',
  onCreated,
}: {
  agentId?: string;
  onCreated?: () => void;
}) {
  const state = useAgentsV2();
  const [mode, setMode] = useState<ComposerModeV2>('task');
  const [text, setText] = useState('');
  const [goalId, setGoalId] = useState('');
  const [localAgent, setLocalAgent] = useState('');
  const [busy, setBusy] = useState(false);

  const agents = state.agents;
  const selected = agentId || localAgent || agents[0]?.id || '';
  const goals = useMemo(
    () => state.workGoals.filter((goal) => goal.agent_id === selected),
    [state.workGoals, selected],
  );
  const { title, body } = splitText(text);
  const canSubmit = Boolean(selected && title) && !busy;

  const submit = async (runNow = false) => {
    if (!canSubmit) return;
    setBusy(true);
    try {
      if (mode === 'task') {
        await createTask(
          selected,
          { title, brief: body, goalId: goalId || undefined },
          runNow,
        );
      } else if (mode === 'goal') {
        await createGoal(selected, { title, intent: body });
        setMode('task');
      } else {
        await sendMessage(selected, text.trim());
        selectAgent(selected, 'chat');
      }
      setText('');
      onCreated?.();
    } finally {
      setBusy(false);
    }
  };

  if (agents.length === 0) {
    return (
      <div className="a2-composer-card">
        <p className="a2-section__empty">Hire an agent before creating work.</p>
      </div>
    );
  }

  return (
    <div className="a2-composer-card">
      <div className="a2-composer-card__head">
        <div className="a2-modes" role="tablist" aria-label="Work type">
          {MODES.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={mode === item.id}
              className={`a2-mode${mode === item.id ? ' is-active' : ''}`}
              onClick={() => setMode(item.id)}
            >
              {item.label}
            </button>
          ))}
          <button
            type="button"
            className="a2-mode"
            disabled
            title="Recurring work arrives with the trigger engine"
          >
            Routine
          </button>
          <button
            type="button"
            className="a2-mode"
            disabled
            title="Teach arrives with the recorder and replay surface"
          >
            Teach
          </button>
        </div>
        {!agentId && (
          <Select
            aria-label="Agent"
            value={selected}
            onChange={(event) => setLocalAgent(event.target.value)}
          >
            {agents.map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.display_name || agent.name}
              </option>
            ))}
          </Select>
        )}
        {mode === 'task' && goals.length > 0 && (
          <Select
            aria-label="Goal"
            value={goalId}
            onChange={(event) => setGoalId(event.target.value)}
          >
            <option value="">No goal</option>
            {goals.map((goal) => (
              <option key={goal.id} value={goal.id}>
                {goal.title}
              </option>
            ))}
          </Select>
        )}
      </div>
      <TextArea
        value={text}
        onChange={(event) => setText(event.target.value)}
        rows={3}
        placeholder={
          mode === 'task'
            ? 'Task title on the first line, then the brief…'
            : mode === 'goal'
              ? 'Goal title on the first line, then why it matters…'
              : 'Message the agent…'
        }
        disabled={busy}
        aria-label={`New ${mode}`}
      />
      <div className="a2-composer-card__foot">
        <span className="a2-composer__hint">
          {mode === 'task'
            ? 'Creates a task. Run it now or from the board.'
            : mode === 'goal'
              ? 'A standing goal can collect tasks.'
              : 'Chats create direct runs.'}
        </span>
        <div className="a2-composer__actions">
          {mode === 'task' && (
            <Button size="sm" variant="primary" disabled={!canSubmit} onClick={() => void submit(true)}>
              <AppIcon name="play" size={13} />
              Create & run
            </Button>
          )}
          <Button
            size="sm"
            variant={mode === 'task' ? 'secondary' : 'primary'}
            disabled={!canSubmit}
            onClick={() => void submit(false)}
          >
            {mode === 'task' ? 'Create task' : mode === 'goal' ? 'Create goal' : 'Send message'}
          </Button>
        </div>
      </div>
    </div>
  );
}
