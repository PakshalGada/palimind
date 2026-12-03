import { StatusMark } from '../../../../ui/StatusMark';

const LABELS: Record<string, string> = {
  idle: 'Idle',
  working: 'Working',
  waiting: 'Waiting',
  paused: 'Paused',
  disabled: 'Disabled',
  error: 'Error',
};

export function StatusPill({ status, label }: { status: string; label?: string }) {
  const text = label || LABELS[status] || status;
  return (
    <span className={`a2-status a2-status--${status}`}>
      <StatusMark status={status} size={12} />
      <span>{text}</span>
    </span>
  );
}
