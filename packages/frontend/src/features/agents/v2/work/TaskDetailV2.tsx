import { AppIcon } from '../../../../ui/AppIcon';
import { Button, Chip, Select } from '../../../../ui/primitives';
import { useState } from 'react';
import { StatusPill } from '../components/StatusPill';
import { reassignTask, handoffTask, useAgentsV2 } from '../store/agentsStore';
import type { ReviewV2, TaskV2 } from '../types';

export default function TaskDetailV2({
  task,
  busy,
  onRun,
  onStop,
  onClose,
  onReopen,
  onOpenReview,
  onDismiss,
}: {
  task: TaskV2;
  busy?: boolean;
  onRun: () => void;
  onStop: () => void;
  onClose: () => void;
  onReopen: () => void;
  onOpenReview: (review: ReviewV2) => void;
  onDismiss: () => void;
}) {
  const running = task.status === 'running' || task.status === 'waiting';
  const state = useAgentsV2();
  const [reassignTo, setReassignTo] = useState(task.agent_id);
  const [handoffOpen, setHandoffOpen] = useState(false);
  const [handoffAgent, setHandoffAgent] = useState('');
  const [handoffBrief, setHandoffBrief] = useState('');
  return (
    <aside className="a2-task-detail" aria-label={`Task ${task.title}`}>
      <header className="a2-task-detail__head">
        <div>
          <p className="a2-eyebrow">Task</p>
          <h2 className="a2-task-detail__title">{task.title}</h2>
        </div>
        <Button size="sm" variant="ghost" onClick={onDismiss} aria-label="Close task panel">
          <AppIcon name="cross" size={14} />
        </Button>
      </header>

      <div className="a2-task-detail__meta">
        <StatusPill status={task.status} />
        <Chip tone="muted">{task.agent.display_name || task.agent.name}</Chip>
        {task.goal && <Chip tone="muted">{task.goal.title}</Chip>}
        {Boolean(task.metadata?.redo_of) && <Chip tone="muted">revision</Chip>}
      </div>

      {task.brief && <p className="a2-task-detail__brief">{task.brief}</p>}
      {task.error && <p className="a2-task-detail__error">{task.error}</p>}

      <div className="a2-task-detail__actions">
        {running ? (
          <Button size="sm" variant="ghost" disabled={busy} onClick={onStop}>
            <AppIcon name="stop" size={12} />
            Stop
          </Button>
        ) : (
          <Button size="sm" variant="primary" disabled={busy || task.status === 'completed'} onClick={onRun}>
            <AppIcon name="play" size={12} />
            Run
          </Button>
        )}
        {task.status === 'completed' || task.status === 'failed' || task.status === 'cancelled' ? (
          <Button size="sm" disabled={busy} onClick={onReopen}>
            Reopen
          </Button>
        ) : (
          <Button size="sm" variant="ghost" disabled={busy || running} onClick={onClose}>
            Close
          </Button>
        )}
      </div>

      <div className="a2-task-detail__actions">
        <Select
          aria-label="Reassign task"
          value={reassignTo}
          onChange={(event) => setReassignTo(event.target.value)}
          disabled={busy || running}
        >
          {state.agents.map((agent) => (
            <option key={agent.id} value={agent.id}>
              {agent.display_name || agent.name}
            </option>
          ))}
        </Select>
        <Button
          size="sm"
          variant="ghost"
          disabled={busy || running || reassignTo === task.agent_id}
          onClick={() => void reassignTask(task.id, reassignTo)}
        >
          Reassign
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => setHandoffOpen((value) => !value)}>
          Handoff
        </Button>
      </div>

      {handoffOpen && (
        <div className="a2-task-detail__section">
          <h3 className="a2-panel__title">Handoff</h3>
          <Select
            aria-label="Hand off to agent"
            value={handoffAgent}
            onChange={(event) => setHandoffAgent(event.target.value)}
          >
            <option value="">Choose an agent…</option>
            {state.agents.map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.display_name || agent.name}
              </option>
            ))}
          </Select>
          <textarea
            className="ui-textarea"
            rows={3}
            value={handoffBrief}
            onChange={(event) => setHandoffBrief(event.target.value)}
            placeholder="What should the next agent do? The parent result is attached."
          />
          <Button
            size="sm"
            variant="primary"
            disabled={!handoffAgent || busy}
            onClick={async () => {
              await handoffTask(task, {
                agentId: handoffAgent,
                groupId: task.group_id,
                brief: handoffBrief,
              });
              setHandoffOpen(false);
              setHandoffAgent('');
              setHandoffBrief('');
            }}
          >
            Create handoff task
          </Button>
        </div>
      )}

      {task.pending_review && (
        <button
          type="button"
          className="a2-task-detail__review"
          onClick={() => onOpenReview(task.pending_review as ReviewV2)}
        >
          <span className="a2-mono">Awaiting review</span>
          <span>{task.pending_review.title}</span>
          <AppIcon name="arrow-right" size={12} />
        </button>
      )}

      {task.latest_run && (
        <section className="a2-task-detail__section">
          <h3 className="a2-panel__title">Latest run</h3>
          <div className="a2-task-detail__run">
            <StatusPill status={task.latest_run.status} />
            <span className="a2-mono">{task.latest_run.id.slice(0, 14)}</span>
          </div>
          {task.latest_run.output && (
            <p className="a2-task-detail__output">{task.latest_run.output}</p>
          )}
          {task.latest_run.artifacts.length > 0 && (
            <ul className="a2-list">
              {task.latest_run.artifacts.map((artifact, index) => (
                <li key={String(artifact.id || index)} className="a2-list__item">
                  <span>{String(artifact.title || artifact.name || 'Artifact')}</span>
                  <span className="a2-mono">{String(artifact.type || 'file')}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {task.runs.length > 1 && (
        <section className="a2-task-detail__section">
          <h3 className="a2-panel__title">Run history</h3>
          <ul className="a2-list">
            {task.runs.slice(0, 8).map((run) => (
              <li key={run.id} className="a2-list__item">
                <span className="a2-mono">{run.id.slice(0, 14)}</span>
                <span className="a2-mono">{run.status}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <Button
        size="sm"
        variant="ghost"
        disabled
        title="Standing triggers arrive in the proactive phase"
      >
        <AppIcon name="clock" size={12} />
        Make recurring
      </Button>
    </aside>
  );
}
