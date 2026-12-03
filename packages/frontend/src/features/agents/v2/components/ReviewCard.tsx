import { useState } from 'react';
import { AppIcon } from '../../../../ui/AppIcon';
import { Button } from '../../../../ui/primitives';
import type { ReviewV2 } from '../types';

function age(seconds: number): string {
  if (seconds < 60) return `${Math.max(1, Math.round(seconds))}s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
  return `${Math.round(seconds / 3600)}h ago`;
}

export default function ReviewCard({
  review,
  busy,
  compact = false,
  onApprove,
  onBlock,
  onAnswer,
  onOpen,
}: {
  review: ReviewV2;
  busy?: boolean;
  compact?: boolean;
  onApprove: (scope: string) => void;
  onBlock: () => void;
  onAnswer: (answer: string) => void;
  onOpen?: () => void;
}) {
  const [answer, setAnswer] = useState('');
  const summary = String(review.evidence.summary || review.summary || '');
  const options = Array.isArray(review.evidence.options)
    ? review.evidence.options.map(String)
    : [];

  return (
    <article className={`a2-review${compact ? ' a2-review--compact' : ''}`}>
      <header className="a2-review__head">
        <span className={`a2-review__kind a2-review__kind--${review.kind}`}>
          {review.kind === 'question' ? 'Question' : review.kind === 'takeover' ? 'Takeover' : 'Approval'}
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
          <div className="a2-review__actions">
            <Button
              size="sm"
              variant="primary"
              disabled={busy}
              onClick={() => onApprove('once')}
            >
              Allow once
            </Button>
            <Button size="sm" disabled={busy} onClick={() => onApprove('agent')}>
              Always allow
            </Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={onBlock}>
              Block
            </Button>
          </div>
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
