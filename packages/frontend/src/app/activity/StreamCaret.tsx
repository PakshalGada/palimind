/** Blinking text caret for live reasoning/streaming copy. */
export function StreamCaret({ className = '' }: { className?: string }) {
  return <span className={`ui-stream-caret ${className}`.trim()} aria-hidden="true" />;
}
