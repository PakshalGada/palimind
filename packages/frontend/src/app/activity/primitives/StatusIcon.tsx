import type { ToolStatus } from '../model';
import { AppIcon, type AppIconName } from '../../../ui/AppIcon';
import { Spinner } from '../../../ui/Spinner';

type Status = ToolStatus | 'running' | 'success' | 'error' | 'pending';

const GLYPHS: Record<string, AppIconName> = {
  queued: 'dot',
  pending: 'dot',
  running: 'checker',
  awaiting_approval: 'diamond',
  success: 'check',
  error: 'cross',
  denied: 'cross',
  cancelled: 'pause',
  paused: 'pause',
  stopped: 'pause',
};

export function StatusIcon({
  status,
  label,
  animate = true,
}: {
  status: Status;
  /** Only for a status icon that carries the whole meaning. */
  label?: string;
  size?: number;
  animate?: boolean;
}) {
  const glyph = GLYPHS[status] ?? GLYPHS.queued;
  return (
    <span className={`act-status act-status--${status}`} data-status={status}>
      <span
        key={status}
        className={`act-status__glyph ${animate ? 'act-status__glyph--live' : ''}`}
      >
        {status === 'running' && animate ? (
          <Spinner size={16} label={label ?? 'Running'} decorative={!label} />
        ) : (
          <AppIcon name={glyph} size={16} label={label} />
        )}
      </span>
    </span>
  );
}
