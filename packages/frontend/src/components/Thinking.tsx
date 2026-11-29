import type { CSSProperties } from 'react';
import { Spinner } from '../ui/Spinner';

/**
 * Small loading mark used by legacy call sites. The old visual variants are
 * kept as an API but now share the single SVG spinner family.
 */
export type ThinkingVariant = 'orbit' | 'trace' | 'mesh' | 'ripple' | 'beacon' | 'bars';

interface ThinkingProps {
  variant?: ThinkingVariant;
  size?: number;
  className?: string;
  style?: CSSProperties;
  title?: string;
}

export default function Thinking({
  size = 16,
  className = '',
  style,
  title,
}: ThinkingProps) {
  return (
    <span
      className={`tk tk--spinner${className ? ` ${className}` : ''}`}
      style={{ width: size, height: size, display: 'inline-flex', ...style }}
    >
      <Spinner size={size} label={title ?? 'Loading'} decorative={!title} />
    </span>
  );
}
