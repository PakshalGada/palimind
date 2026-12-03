import { useEffect, useMemo, useState } from 'react';
import { AppIcon } from '../../../../ui/AppIcon';
import { Button, EmptyState, ProgressBar, Select, SkeletonList } from '../../../../ui/primitives';
import { StatusMark } from '../../../../ui/StatusMark';
import { StatusPill } from '../components/StatusPill';
import TaskDetailV2 from './TaskDetailV2';
import WorkComposer from './WorkComposer';
import {
  closeTask,
  openIndex,
  refreshTask,
  refreshWork,
  reopenTask,
  runTask,
  selectTask,
  setGoalState,
  stopTask,
  useAgentsV2,
} from '../store/agentsStore';
import type { TaskV2 } from '../types';

const VIEWS = ['board', 'list', 'calendar', 'timeline'] as const;
type WorkView = (typeof VIEWS)[number];

const BOARD_COLUMNS: { id: string; label: string; statuses: string[] }[] = [
  { id: 'backlog', label: 'Backlog', statuses: ['backlog'] },
  { id: 'queued', label: 'Queued', statuses: ['queued'] },
  { id: 'running', label: 'Running', statuses: ['running', 'waiting'] },
  { id: 'review', label: 'Review', statuses: ['review'] },
  { id: 'completed', label: 'Done', statuses: ['completed'] },
  { id: 'closed', label: 'Closed', statuses: ['failed', 'cancelled'] },
];

function TaskCard({ task, onOpen }: { task: TaskV2; onOpen: () => void }) {
  return (
    <button type="button" className="a2-task-card" onClick={onOpen}>
      <span className="a2-task-card__top">
        <StatusMark status={task.status === 'waiting' ? 'waiting' : task.status} size={11} />
        <span className="a2-task-card__title">{task.title}</span>
      </span>
      <span className="a2-task-card__meta">
        <span>{task.agent.display_name || task.agent.name}</span>
        {task.goal && <span>{task.goal.title}</span>}
        {task.priority > 0 && <span>P{task.priority}</span>}
      </span>
      {task.latest_run_status && (
        <span className="a2-mono">run · {task.latest_run_status}</span>
      )}
    </button>
  );
}

export default function WorkSurfaceV2({ agentId = '' }: { agentId?: string }) {
  const state = useAgentsV2();
  const [view, setView] = useState<WorkView>('board');
  const [statusFilter, setStatusFilter] = useState('');
  const [composerOpen, setComposerOpen] = useState(false);

  useEffect(() => {
    void refreshWork(agentId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agentId]);

  const tasks = useMemo(() => {
    const scoped = agentId
      ? state.workTasks.filter((task) => task.agent_id === agentId)
      : state.workTasks;
    if (!statusFilter) return scoped;
    return scoped.filter((task) => task.status === statusFilter);
  }, [state.workTasks, agentId, statusFilter]);

  const goals = useMemo(
    () => (agentId ? state.workGoals.filter((goal) => goal.agent_id === agentId) : state.workGoals),
    [state.workGoals, agentId],
  );

  const selectedTask = tasks.find((task) => task.id === state.selectedTaskId) ?? null;

  const open = (task: TaskV2) => {
    selectTask(task.id);
    void refreshTask(task.id);
  };

  return (
    <div className="a2-work">
      <header className="a2-work__head">
        <div>
          <p className="a2-eyebrow">Work</p>
          <h1 className="a2-title">Goals, tasks and runs</h1>
          <p className="a2-subtitle">
            Create a task, run it, then review the outcome. Chat is one way to create work.
          </p>
        </div>
        <div className="a2-work__head-actions">
          <Button size="sm" onClick={() => setComposerOpen((value) => !value)}>
            <AppIcon name="plus" size={13} />
            New work
          </Button>
          {!agentId && (
            <Button size="sm" variant="ghost" onClick={openIndex}>
              Control room
            </Button>
          )}
        </div>
      </header>

      {composerOpen && <WorkComposer agentId={agentId} />}

      {goals.length > 0 && (
        <section className="a2-goals" aria-label="Goals">
          {goals.slice(0, 6).map((goal) => (
            <div key={goal.id} className="a2-goal">
              <div className="a2-goal__head">
                <span className="a2-goal__title">{goal.title}</span>
                <span className="a2-mono">{goal.status}</span>
              </div>
              <ProgressBar value={goal.progress / 100} showPercent={false} />
              <div className="a2-goal__foot">
                <span className="a2-mono">
                  {goal.counts.completed || 0}/{goal.counts.total || 0} tasks
                </span>
                <span className="a2-goal__actions">
                  {goal.status === 'active' ? (
                    <button type="button" className="a2-link" onClick={() => void setGoalState(goal.id, 'pause')}>
                      Pause
                    </button>
                  ) : goal.status === 'paused' ? (
                    <button type="button" className="a2-link" onClick={() => void setGoalState(goal.id, 'resume')}>
                      Resume
                    </button>
                  ) : null}
                  <button type="button" className="a2-link" onClick={() => void setGoalState(goal.id, 'complete')}>
                    Complete
                  </button>
                </span>
              </div>
            </div>
          ))}
        </section>
      )}

      <div className="a2-work__toolbar">
        <div className="a2-modes" role="tablist" aria-label="Work view">
          {VIEWS.map((item) => (
            <button
              key={item}
              type="button"
              role="tab"
              aria-selected={view === item}
              className={`a2-mode${view === item ? ' is-active' : ''}`}
              onClick={() => setView(item)}
            >
              {item[0].toUpperCase() + item.slice(1)}
            </button>
          ))}
        </div>
        <Select
          aria-label="Filter status"
          value={statusFilter}
          onChange={(event) => setStatusFilter(event.target.value)}
        >
          <option value="">All statuses</option>
          <option value="backlog">Backlog</option>
          <option value="queued">Queued</option>
          <option value="running">Running</option>
          <option value="review">Review</option>
          <option value="completed">Completed</option>
          <option value="failed">Failed</option>
          <option value="cancelled">Cancelled</option>
        </Select>
        <Button size="sm" variant="ghost" onClick={() => void refreshWork(agentId)}>
          <AppIcon name="refresh" size={13} />
          Refresh
        </Button>
      </div>

      <div className={`a2-work__body${selectedTask ? ' has-detail' : ''}`}>
        <div className="a2-work__main">
          {state.workLoading && tasks.length === 0 ? (
            <SkeletonList rows={4} />
          ) : tasks.length === 0 ? (
            <EmptyState
              glyph={<AppIcon name="checker" size={20} />}
              title="No work yet"
              description="Create a task or a goal. A task becomes a run, and a completed run becomes an outcome to review."
              action={<Button variant="primary" onClick={() => setComposerOpen(true)}>New work</Button>}
            />
          ) : view === 'board' ? (
            <div className="a2-board">
              {BOARD_COLUMNS.map((column) => {
                const items = tasks.filter((task) => column.statuses.includes(task.status));
                return (
                  <section key={column.id} className="a2-board__col">
                    <header className="a2-board__head">
                      <span>{column.label}</span>
                      <span className="a2-section__count">{items.length}</span>
                    </header>
                    <div className="a2-board__cards">
                      {items.map((task) => (
                        <TaskCard key={task.id} task={task} onOpen={() => open(task)} />
                      ))}
                    </div>
                  </section>
                );
              })}
            </div>
          ) : view === 'list' ? (
            <div className="a2-work-list">
              {Object.entries(
                tasks.reduce<Record<string, TaskV2[]>>((groups, task) => {
                  const key = task.goal?.title || 'No goal';
                  groups[key] = [...(groups[key] || []), task];
                  return groups;
                }, {}),
              ).map(([group, items]) => (
                <section key={group} className="a2-work-list__group">
                  <h2 className="a2-panel__title">{group}</h2>
                  {items.map((task) => (
                    <button
                      key={task.id}
                      type="button"
                      className="a2-work-row"
                      onClick={() => open(task)}
                    >
                      <StatusPill status={task.status} />
                      <span className="a2-work-row__title">{task.title}</span>
                      <span className="a2-work-row__agent">{task.agent.display_name || task.agent.name}</span>
                      <span className="a2-mono">{task.latest_run_status || task.origin}</span>
                    </button>
                  ))}
                </section>
              ))}
            </div>
          ) : view === 'calendar' ? (
            <div className="a2-work-list">
              {Object.entries(
                tasks.reduce<Record<string, TaskV2[]>>((groups, task) => {
                  const key = task.due_at ? task.due_at.slice(0, 10) : 'No due date';
                  groups[key] = [...(groups[key] || []), task];
                  return groups;
                }, {}),
              )
                .sort(([a], [b]) => a.localeCompare(b))
                .map(([date, items]) => (
                  <section key={date} className="a2-work-list__group">
                    <h2 className="a2-panel__title">{date}</h2>
                    {items.map((task) => (
                      <button
                        key={task.id}
                        type="button"
                        className="a2-work-row"
                        onClick={() => open(task)}
                      >
                        <StatusPill status={task.status} />
                        <span className="a2-work-row__title">{task.title}</span>
                        <span className="a2-work-row__agent">{task.agent.display_name || task.agent.name}</span>
                      </button>
                    ))}
                  </section>
                ))}
            </div>
          ) : (
            <div className="a2-timeline">
              {[...tasks]
                .sort((a, b) => a.created_at.localeCompare(b.created_at))
                .map((task) => (
                  <button
                    key={task.id}
                    type="button"
                    className="a2-timeline__row"
                    onClick={() => open(task)}
                  >
                    <span className="a2-timeline__time">{task.created_at.slice(11, 16)}</span>
                    <span className="a2-timeline__line" aria-hidden="true" />
                    <StatusMark status={task.status === 'waiting' ? 'waiting' : task.status} size={11} />
                    <span className="a2-timeline__title">{task.title}</span>
                    <span className="a2-mono">{task.agent.display_name || task.agent.name}</span>
                  </button>
                ))}
            </div>
          )}
        </div>

        {selectedTask && (
          <TaskDetailV2
            task={selectedTask}
            busy={Boolean(state.taskBusy[selectedTask.id])}
            onRun={() => void runTask(selectedTask.id)}
            onStop={() => void stopTask(selectedTask.id)}
            onClose={() => void closeTask(selectedTask.id)}
            onReopen={() => void reopenTask(selectedTask.id)}
            onOpenReview={() => {
              selectTask(null);
              openIndex();
            }}
            onDismiss={() => selectTask(null)}
          />
        )}
      </div>
    </div>
  );
}
