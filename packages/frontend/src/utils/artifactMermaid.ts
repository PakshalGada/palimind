/**
 * Shared Mermaid loader for the artifact preview and exports.
 *
 * Palimind ships a single dark palette, so every Mermaid render uses the dark
 * theme. `mermaid.initialize` replaces the whole site config, so every caller
 * has to go through one place or they silently undo each other's settings.
 */

type MermaidApi = typeof import('mermaid').default;

let mermaidPromise: Promise<MermaidApi> | null = null;
let configured = false;

async function getMermaid(): Promise<MermaidApi> {
  if (!mermaidPromise) {
    mermaidPromise = import('mermaid')
      .then(module => module.default)
      .catch(error => {
        // Allow a retry after a failed chunk load instead of caching the error.
        mermaidPromise = null;
        throw error;
      });
  }
  const mermaid = await mermaidPromise;
  if (!configured) {
    mermaid.initialize({
      startOnLoad: false,
      theme: 'dark',
      securityLevel: 'strict',
      fontFamily: 'var(--font-sans)',
      // Without this Mermaid leaves its "Syntax error" bomb graphic appended
      // to <body> on every failed render.
      suppressErrorRendering: true,
    });
    configured = true;
  }
  return mermaid;
}

/** Render a diagram to SVG markup, always removing Mermaid's temp nodes. */
export async function renderMermaid(id: string, code: string): Promise<string> {
  const mermaid = await getMermaid();
  try {
    const { svg } = await mermaid.render(id, code);
    return svg;
  } finally {
    document.getElementById(`d${id}`)?.remove();
    document.getElementById(`i${id}`)?.remove();
  }
}
