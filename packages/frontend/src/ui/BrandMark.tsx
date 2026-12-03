import type { CSSProperties } from 'react';
import './BrandMark.css';

/**
 * The Palimind mark, painted from the transparent logo with a CSS mask so it
 * always takes the surrounding text colour: white on dark, inverted (ink) on
 * light, and any muted tone a caller opts into.
 */
export default function BrandMark({
  size = 24,
  className = '',
  label,
}: {
  /** Height and width of the mark's square box, in pixels. */
  size?: number;
  className?: string;
  label?: string;
}) {
  return (
    <span
      className={`brand-mark${className ? ` ${className}` : ''}`}
      style={{ '--brand-mark-size': `${size}px` } as CSSProperties}
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    />
  );
}
