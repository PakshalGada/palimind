import { useEffect } from 'react';
import { AppIcon } from '../../../ui/AppIcon';
import { Button, EmptyState, SkeletonList } from '../../../ui/primitives';
import { StatusMark } from '../../../ui/StatusMark';
import { StatusPill } from './components/StatusPill';
import ReviewCard from './components/ReviewCard';
import {
  decideReview,
  openNewAgent,
  refreshControlRoom,
  selectAgent,
  stopRunById,
  useAgentsV2,
} from './store/agentsStore';

const PRESETS = [
  { id: 'research', label: 'Research analyst', copy: 'Reads sources, writes briefs.' },
  { id: 'ops', label: 'Ops assistant', copy: 'Keeps work moving and flagged.' },
  { id: 'engineering', label: 'Engineering partner', copy: 'Works in your codebase.' },
  { id: 'finance', label: 'Finance analyst', copy: 'Reads tables and reconciles.' },
];

function sectionEmpty(text: string) {
  return <p className="a2-section__empty">{text}</p>;
}

export default function AgentIndexV2() {
  const state = useAgentsV2();
  const room = state.controlRoom;
  const agents = room?.agents?.length ? room.agents : state.agents;
  const counts = room?.counts || {
    agents: agents.length,
    working: 0,
    needs_you: state.reviews.length,
    scheduled: 0,
    budget_used: 0,
  };

  useEffect(() => {
    void refreshControlRoom();
  }, []);

  if (!state.loaded && state.controlLoading) {
    return (
      <div className="a2-index">
        <div className="a2-index__loading">
          <SkeletonList rows={4} />
        </div>
      </div>
    );
  }

  return (
    <div className="a2-index">
      <header className="a2-index__head">
        <div>
          <p className="a2-eyebrow">Control room</p>
          <h1 className="a2-title">Agents</h1>
          <p className="a2-subtitle">What needs you, what is running, and what is next.</p>
        </div>
        <div className="a2-index__head-actions">
          <span className={`a2-strip__wire${state.connected ? ' is-on' : ''}`}>
            {state.connected ? 'Live' : 'Reconnecting'}
          </span>
          <Button variant="primary" onClick={() => openNewAgent()}>
            <AppIcon name="plus" size={14} />
            New agent
          </Button>
        </div>
      </header>

      <div className="a2-strip" role="status" aria-label="Control room status">
        <span><b>{counts.working}</b> working</span>
        <span><b>{counts.needs_you}</b> need you</span>
        <span><b>{counts.scheduled}</b> scheduled</span>
        <span><b>{counts.agents}</b> agents</span>
        <span className="a2-strip__budget">
          {counts.budget_used > 0 ? `$${counts.budget_used.toFixed(2)} today` : 'No spend today'}
        </span>
      </div>

      {state.error && <div className="a2-banner a2-banner--error">{state.error}</div>}

      {agents.length === 0 ? (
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
        <>
          <section className="a2-section" aria-labelledby="a2-needs-you">
            <div className="a2-section__head">
              <h2 id="a2-needs-you" className="a2-section__title">Needs you</h2>
              <span className="a2-section__count">{state.reviews.length}</span>
            </div>
            {state.reviews.length === 0
              ? sectionEmpty('Nothing needs your decision right now.')
              : (
                <div className="a2-reviews">
                  {state.reviews.map((review) => (
                    <ReviewCard
                      key={review.id}
                      review={review}
                      busy={Boolean(state.reviewBusy[review.id])}
                      onApprove={(scope, preference, args) => void decideReview(review.id, 'approve', { scope, preference, args })}
                      onBlock={() => void decideReview(review.id, 'block')}
                      onAnswer={(answer) => void decideReview(review.id, 'answer', { answer })}
                      onChanges={(decision) => void decideReview(review.id, 'changes', { decision })}
                      onOpen={() => void selectAgent(review.agent_id, 'chat')}
                    />
                  ))}
                </div>
              )}
          </section>

          <section className="a2-section" aria-labelledby="a2-working">
            <div className="a2-section__head">
              <h2 id="a2-working" className="a2-section__title">Working now</h2>
              <span className="a2-section__count">{room?.working.length || 0}</span>
            </div>
            {!room?.working.length
              ? sectionEmpty('No agent is running right now.')
              : (
                <div className="a2-working">
                  {room.working.map((run) => (
                    <article key={run.run_id} className="a2-working__card">
                      <div className="a2-working__top">
                        <StatusMark status="working" size={12} />
                        <span className="a2-working__agent">{run.agent.display_name || run.agent.name}</span>
                        <span className="a2-mono">{run.run_id.slice(0, 12)}</span>
                      </div>
                      <p className="a2-working__title">{run.title}</p>
                      <p className="a2-working__step">{run.step}</p>
                      <div className="a2-working__actions">
                        {run.controls.stop && (
                          <Button size="sm" variant="ghost" onClick={() => void stopRunById(run.run_id)}>
                            <AppIcon name="stop" size={12} />
                            Stop
                          </Button>
                        )}
                        <Button size="sm" variant="ghost" onClick={() => void selectAgent(run.agent.id, 'chat')}>
                          Open
                        </Button>
                      </div>
                    </article>
                  ))}
                </div>
              )}
          </section>

          <div className="a2-columns">
            <section className="a2-section" aria-labelledby="a2-upcoming">
              <div className="a2-section__head">
                <h2 id="a2-upcoming" className="a2-section__title">Upcoming</h2>
                <span className="a2-section__count">{room?.upcoming.length || 0}</span>
              </div>
              {!room?.upcoming.length
                ? sectionEmpty('No schedules yet. Standing goals and triggers arrive in the next phase.')
                : (
                  <ul className="a2-upcoming">
                    {room.upcoming.map((item) => (
                      <li key={item.trigger_id} className="a2-upcoming__row">
                        <span className="a2-upcoming__time">{item.next_fire_at || item.schedule}</span>
                        <span className="a2-upcoming__agent">{item.agent.display_name || item.agent.name}</span>
                        <span className="a2-upcoming__label">{item.label}</span>
                      </li>
                    ))}
                  </ul>
                )}
            </section>

            <section className="a2-section" aria-labelledby="a2-outcomes">
              <div className="a2-section__head">
                <h2 id="a2-outcomes" className="a2-section__title">Outcomes</h2>
                <span className="a2-section__count">{room?.outcomes.length || 0}</span>
              </div>
              {!room?.outcomes.length
                ? sectionEmpty('Completed work will land here for review.')
                : (
                  <div className="a2-outcomes">
                    {room.outcomes.slice(0, 6).map((outcome) => (
                      <button
                        key={outcome.run_id}
                        type="button"
                        className="a2-outcome"
                        onClick={() => void selectAgent(outcome.agent.id, 'chat')}
                      >
                        <span className="a2-outcome__agent">{outcome.agent.display_name || outcome.agent.name}</span>
                        <span className="a2-outcome__title">{outcome.title}</span>
                        <span className="a2-outcome__summary">{outcome.summary}</span>
                      </button>
                    ))}
                  </div>
                )}
            </section>
          </div>

          <section className="a2-section" aria-labelledby="a2-agents">
            <div className="a2-section__head">
              <h2 id="a2-agents" className="a2-section__title">Agents</h2>
              <span className="a2-section__count">{agents.length}</span>
            </div>
            <div className="a2-grid">
              {agents.map((agent) => (
                <button
                  key={agent.id}
                  type="button"
                  className="a2-card"
                  onClick={() => void selectAgent(agent.id, 'home')}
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
          </section>
        </>
      )}
    </div>
  );
}
