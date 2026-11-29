import { LiveTimer } from '../primitives/LiveTimer';
import { Spinner } from '../../../ui/Spinner';

/**
 * The optimistic preamble. Deliberately containerless: a spinner, one status
 * line and a timer. No halo and no card.
 */
export function ThinkingIndicator({ startedAt }: { startedAt?: number }) {
  return (
    <div className="act-thinking act-thinking--live" role="status" aria-label="Thinking">
      <span className="act-thinking__glyph" aria-hidden="true">
        <Spinner size={16} decorative />
      </span>
      <span className="act-thinking__label">Thinking</span>
      {startedAt != null && (
        <span className="act-thinking__timer">
          <LiveTimer startedAt={startedAt} active />
        </span>
      )}
      <span className="act-visually-hidden">Thinking</span>
    </div>
  );
}
