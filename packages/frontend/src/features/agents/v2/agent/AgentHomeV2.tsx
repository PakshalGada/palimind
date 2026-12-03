import type { ReactNode } from 'react';
import { AppIcon } from '../../../../ui/AppIcon';
import { Button, SkeletonList } from '../../../../ui/primitives';
import { StatusMark } from '../../../../ui/StatusMark';
import ReviewCard from '../components/ReviewCard';
import {
  decideReview,
  openIndex,
  setAgentTab,
  stopRun,
  useAgentsV2,
} from '../store/agentsStore';
import type { AgentHomeV2, ReviewV2 } from '../types';

function Panel({
  title,
  count,
  action,
  children,
}: {
  title: string;
  count?: number;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="a2-panel">
      <div className="a2-panel__head">
        <h2 className="a2-panel__title">{title}</h2>
        {count != null && <span className="a2-section__count">{count}</span>}
        {action && <span className="a2-panel__action">{action}</span>}
      </div>
      {children}
    </section>
  );
}

export default function AgentHomeV2({ agentId, home, loading }: {
  agentId: string;
  home: AgentHomeV2 | null;
  loading: boolean;
}) {
  const state = useAgentsV2();

  if (!home) {
    return (
      <div className="a2-home">
        {loading ? <SkeletonList rows={4} /> : <p className="a2-section__empty">Loading agent home…</p>}
      </div>
    );
  }

  const now = home.now;
  const review = now.waiting_review as ReviewV2 | undefined;
  const agentName = home.agent.display_name || home.agent.name;
  const active = Boolean(now.run);

  return (
    <div className="a2-home">
      <section className={`a2-now${active ? ' is-active' : ''}`}>
        <div className="a2-now__head">
          <p className="a2-eyebrow">Now</p>
          <span className={`a2-now__state${active ? ' is-active' : ''}`}>
            <StatusMark status={active ? (home.agent.status === 'waiting' ? 'waiting' : 'working') : 'idle'} size={12} />
            {active ? now.step : 'Ready for work'}
          </span>
        </div>

        {active && now.run ? (
          <>
            <h2 className="a2-now__title">{now.task?.title || now.run.input || 'Working'}</h2>
            {now.plan.length > 0 && (
              <ul className="a2-plan">
                {now.plan.slice(-8).map((item, index) => (
                  <li key={`${item.label}-${index}`} className="a2-plan__item">
                    <StatusMark status={item.status === 'running' ? 'working' : 'done'} size={12} />
                    <span>{item.label || item.kind}</span>
                  </li>
                ))}
              </ul>
            )}
            <div className="a2-now__foot">
              <span className="a2-mono">
                {Object.keys(now.usage || {}).length
                  ? `${Number(now.usage.prompt_tokens || 0) + Number(now.usage.completion_tokens || 0)} tokens`
                  : 'working'}
              </span>
              <div className="a2-now__actions">
                {now.controls.stop && (
                  <Button size="sm" variant="ghost" onClick={() => void stopRun(agentId)}>
                    <AppIcon name="stop" size={12} />
                    Stop
                  </Button>
                )}
                <Button size="sm" onClick={() => setAgentTab(agentId, 'chat')}>
                  Open chat
                </Button>
              </div>
            </div>
            {review && (
              <div className="a2-now__review">
                <ReviewCard
                  compact
                  review={review}
                  busy={Boolean(state.reviewBusy[review.id])}
                  onApprove={(scope, preference, args) => void decideReview(review.id, 'approve', { scope, preference, args })}
                  onBlock={() => void decideReview(review.id, 'block')}
                  onAnswer={(answer) => void decideReview(review.id, 'answer', { answer })}
                  onChanges={(decision) => void decideReview(review.id, 'changes', { decision })}
                  onOpen={() => setAgentTab(agentId, 'chat')}
                />
              </div>
            )}
          </>
        ) : (
          <div className="a2-now__idle">
            <h2 className="a2-now__title">Start with a task.</h2>
            <p className="a2-subtitle">
              {agentName} is ready. Describe the outcome you want, or pick something from the
              workspace.
            </p>
            <Button variant="primary" onClick={() => setAgentTab(agentId, 'chat')}>
              <AppIcon name="chat" size={13} />
              Give work
            </Button>
          </div>
        )}
      </section>

      <div className="a2-panels">
        <Panel title="Goals" count={home.goals.length} action={
          <button type="button" className="a2-link" onClick={() => setAgentTab(agentId, 'work')}>
            Work
          </button>
        }>
          {home.goals.length === 0 ? (
            <p className="a2-section__empty">No standing goals yet. Goals and recurring work arrive next.</p>
          ) : (
            <ul className="a2-list">
              {home.goals.map((goal, index) => (
                <li key={String(goal.id || index)} className="a2-list__item">
                  <span>{String(goal.title || 'Goal')}</span>
                  <span className="a2-mono">{String(goal.progress || 0)}%</span>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Outcomes" count={home.outcomes.length}>
          {home.outcomes.length === 0 ? (
            <p className="a2-section__empty">Completed work will land here.</p>
          ) : (
            <ul className="a2-list">
              {home.outcomes.slice(0, 5).map((outcome) => (
                <li key={outcome.run_id} className="a2-list__item">
                  <span>{outcome.title}</span>
                  <span className="a2-mono">{outcome.summary}</span>
                  {outcome.needs_review && (
                    <button type="button" className="a2-link" onClick={openIndex}>
                      Review
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Activity" count={home.activity.length}>
          {home.activity.length === 0 ? (
            <p className="a2-section__empty">Tool calls and decisions will appear here.</p>
          ) : (
            <ul className="a2-activity">
              {home.activity.slice(0, 8).map((item, index) => (
                <li key={`${item.run_id}-${index}`} className="a2-activity__row">
                  <StatusMark status={item.status === 'error' ? 'error' : 'done'} size={11} />
                  <span className="a2-activity__label">{item.label}</span>
                  <span className="a2-activity__at">{String(item.at).slice(11, 16)}</span>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Schedule" count={home.schedule.length}>
          {home.schedule.length === 0 ? (
            <p className="a2-section__empty">No triggers yet. Schedule work in a later phase.</p>
          ) : (
            <ul className="a2-list">
              {home.schedule.map((item) => (
                <li key={item.trigger_id}>{item.label}</li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Memory" count={home.memory.length}>
          {home.memory.length === 0 ? (
            <p className="a2-section__empty">Nothing remembered yet. Preferences learn from reviews.</p>
          ) : (
            <ul className="a2-list">
              {home.memory.map((item, index) => (
                <li key={String(item.id || index)}>{String(item.content || '')}</li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Workspace" count={home.workspace.files.length}>
          {home.workspace.files.length === 0 ? (
            <p className="a2-section__empty">Files the agent writes will appear here.</p>
          ) : (
            <ul className="a2-list a2-list--files">
              {home.workspace.files.slice(0, 8).map((file) => (
                <li key={file.path} className="a2-list__item">
                  <span>{file.name}</span>
                  <span className="a2-mono">{Math.max(1, Math.round(file.size / 1024))} KB</span>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>
    </div>
  );
}
