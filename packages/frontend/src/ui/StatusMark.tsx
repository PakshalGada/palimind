import { Check, Circle, Clock, Diamond, Pause, X } from 'lucide-react';
import { Spinner } from './Spinner';

/**
 * One SVG mark per status, using the same family and stroke as the app icons.
 * Busy states use the shared spinner; settled states are static.
 */
export function StatusMark({
  status,
  size = 14,
  label,
}: {
  status: string;
  size?: number;
  label?: string;
}) {
  const common = {
    size,
    strokeWidth: 1.75,
    role: label ? ('img' as const) : undefined,
    'aria-label': label,
    'aria-hidden': label ? undefined : true,
    focusable: 'false' as const,
  };
  switch (status) {
    case 'working':
    case 'running':
      return <Spinner size={size} label={label ?? 'Running'} decorative={!label} />;
    case 'waiting':
    case 'awaiting_approval':
      return <Diamond {...common} />;
    case 'error':
    case 'denied':
      return <X {...common} />;
    case 'paused':
    case 'cancelled':
    case 'stopped':
      return <Pause {...common} />;
    case 'scheduled':
      return <Clock {...common} />;
    case 'success':
    case 'completed':
    case 'done':
      return <Check {...common} />;
    default:
      return <Circle {...common} />;
  }
}
