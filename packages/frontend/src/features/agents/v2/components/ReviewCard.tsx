import { useState } from 'react';
import { AppIcon } from '../../../../ui/AppIcon';
import { Button } from '../../../../ui/primitives';
import type { ReviewV2 } from '../types';

function age(seconds: number): string {
  if (seconds < 60) return `${Math.max(1, Math.round(seconds))}s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
  return `${Math.round(seconds / 3600)}h ago`;
}

const KIND_LABEL: Record<string, string> = {
  approval: 'Approval',
  outcome: 'Outcome',
  question: 'Question',
  takeover: 'Takeover',
};

export default function ReviewCard({
  review,
  busy,
  compact = false,
  onApprove,
  onBlock,
  onAnswer,
  onChanges,
  onOpen,
}: {
  review: ReviewV2;
  busy?: boolean;
  compact?: boolean;
  onApprove: (scope: string, preference?: string, args?: Record<string, unknown>) => void;
  onBlock: () => void;
  onAnswer: (answer: string) => void;
  onChanges?: (decision: string) => void;
  onOpen?: () => void;
}) {
  const [answer, setAnswer] = useState('');
  const [preference, setPreference] = useState('');
  const [changes, setChanges] = useState('');
  const [showChanges, setShowChanges] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [argsText, setArgsText] = useState('');
  const [argError, setArgError] = useState('');
  const summary = String(review.evidence.summary || review.summary || '');
  const options = Array.isArray(review.evidence.options)
    ? review.evidence.options.map(String)
    : [];

  return (
    <article className={`a2-review${compact ? ' a2-review--compact' : ''}`}>
      <header className="a2-review__head">
        <span className={`a2-review__kind a2-review__kind--${review.kind}`}>
          {KIND_LABEL[review.kind] || review.kind}
        </span>
        <span className="a2-review__agent">{review.agent_name || 'Agent'}</span>
        <span className="a2-review__age">{age(review.age_seconds)}</span>
      </header>

      <h3 className="a2-review__title">{review.title}</h3>
      {summary && summary !== review.title && (
        <p className="a2-review__summary">{summary}</p>
      )}

      {review.kind === 'question' ? (
        <div className="a2-review__answer">
          {options.length > 0 && (
            <div className="a2-review__options">
              {options.map((option) => (
                <button
                  key={option}
                  type="button"
                  className="a2-suggestion"
                  disabled={busy}
                  onClick={() => onAnswer(option)}
                >
                  {option}
                </button>
              ))}
            </div>
          )}
          <div className="a2-review__answer-row">
            <input
              className="a2-nav__search"
              value={answer}
              onChange={(event) => setAnswer(event.target.value)}
              placeholder="Type an answer"
              disabled={busy}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && answer.trim()) onAnswer(answer.trim());
              }}
            />
            <Button
              size="sm"
              variant="primary"
              disabled={busy || !answer.trim()}
              onClick={() => onAnswer(answer.trim())}
            >
              Answer
            </Button>
          </div>
        </div>
      ) : review.kind === 'outcome' ? (
        <div className="a2-review__outcome">
          <div className="a2-review__action">
            <code>{String(review.evidence.task_title || review.title)}</code>
            {Array.isArray(review.evidence.artifacts) && review.evidence.artifacts.length > 0 && (
              <span>{review.evidence.artifacts.length} artifact(s)</span>
            )}
          </div>
          <input
            className="a2-nav__search"
            value={preference}
            onChange={(event) => setPreference(event.target.value)}
            placeholder="Always do this (optional preference)"
            disabled={busy}
            aria-label="Preference to learn"
          />
          {showChanges ? (
            <div className="a2-review__changes">
              <textarea
                className="ui-textarea"
                value={changes}
                onChange={(event) => setChanges(event.target.value)}
                rows={3}
                placeholder="What should change?"
                disabled={busy}
              />
              <div className="a2-review__actions">
                <Button
                  size="sm"
                  variant="primary"
                  disabled={busy || !changes.trim()}
                  onClick={() => onChanges?.(changes.trim())}
                >
                  Send changes
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setShowChanges(false)}>
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <div className="a2-review__actions">
              <Button
                size="sm"
                variant="primary"
                disabled={busy}
                onClick={() => onApprove('once', preference.trim())}
              >
                Approve
              </Button>
              <Button
                size="sm"
                disabled={busy || !onChanges}
                onClick={() => setShowChanges(true)}
              >
                Request changes
              </Button>
              <Button size="sm" variant="ghost" disabled={busy} onClick={onBlock}>
                Block
              </Button>
            </div>
          )}
        </div>
      ) : review.kind === 'takeover' ? (
        <div className="a2-review__actions">
          <span className="a2-review__note">Takeover is handled on the Desk surface.</span>
          <Button size="sm" variant="ghost" onClick={onBlock} disabled={busy}>
            Block
          </Button>
        </div>
      ) : (
        <>
          <div className="a2-review__action">
            <code>{review.evidence.tool || 'tool'}</code>
            <span>{review.evidence.action_class || 'action'}</span>
            {review.evidence.resource && <span>{String(review.evidence.resource)}</span>}
          </div>
          {editOpen ? (
            <div className="a2-review__changes">
              <textarea
                className="ui-textarea"
                value={argsText}
                onChange={(event) => {
                  setArgsText(event.target.value);
                  setArgError('');
                }}
                rows={4}
                aria-label="Edit action arguments"
                disabled={busy}
              />
              {argError && <span className="a2-review__error">{argError}</span>}
              <div className="a2-review__actions">
                <Button
                  size="sm"
                  variant="primary"
                  disabled={busy}
                  onClick={() => {
                    try {
                      const parsed = JSON.parse(argsText || '{}');
                      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
                        throw new Error('Arguments must be a JSON object.');
                      }
                      onApprove('once', undefined, parsed as Record<string, unknown>);
                    } catch (error) {
                      setArgError(error instanceof Error ? error.message : 'Invalid JSON');
                    }
                  }}
                >
                  Approve edited
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setEditOpen(false)}>
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <div className="a2-review__actions">
              <Button
                size="sm"
                variant="primary"
                disabled={busy}
                onClick={() => onApprove('once')}
              >
                Allow once
              </Button>
              <Button size="sm" disabled={busy} onClick={() => onApprove('task')}>
                Allow for task
              </Button>
              <Button size="sm" disabled={busy} onClick={() => onApprove('agent')}>
                Always allow
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={() => {
                  setArgsText(JSON.stringify(review.evidence.args || {}, null, 2));
                  setEditOpen(true);
                }}
              >
                Edit
              </Button>
              <Button size="sm" variant="ghost" disabled={busy} onClick={onBlock}>
                Block
              </Button>
            </div>
          )}
        </>
      )}

      {onOpen && (
        <button type="button" className="a2-review__open" onClick={onOpen}>
          <AppIcon name="arrow-right" size={12} />
          Open conversation
        </button>
      )}
    </article>
  );
}
