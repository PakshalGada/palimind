/**
 * Standard SVG spinner in the same 24px, 2px-stroke language as the icon set.
 * CSS owns the rotation so callers only choose a size.
 */
export function Spinner({
  size = 16,
  className = '',
  label = 'Loading',
  decorative = false,
}: {
  size?: number;
  className?: string;
  label?: string;
  decorative?: boolean;
}) {
  return (
    <span
      className={`ui-svg-spinner ${className}`.trim()}
      style={{ width: size, height: size }}
      role={decorative ? undefined : 'status'}
      aria-label={decorative ? undefined : label}
      aria-hidden={decorative ? true : undefined}
    >
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        aria-hidden="true"
        focusable="false"
      >
        <circle cx="12" cy="12" r="9" opacity="0.18" />
        <circle
          cx="12"
          cy="12"
          r="9"
          strokeDasharray="42 57"
          className="ui-svg-spinner__arc"
        />
      </svg>
    </span>
  );
}
