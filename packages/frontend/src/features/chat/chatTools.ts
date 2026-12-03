/**
 * Lightweight event bridge for the chat tool dialogs.
 *
 * The composer, message actions and command palette all need to open the same
 * dialogs, but they live at different depths. A single window event keeps the
 * call sites decoupled from wherever `ChatToolsHost` is mounted.
 */
export type ChatTool =
  | 'context'
  | 'memory'
  | 'continuity'
  | 'search'
  | 'trust'
  | 'model'
  | 'share'
  | 'research';

export const CHAT_TOOL_EVENT = 'palimind:open-chat-tool';

export function openChatTool(tool: ChatTool): void {
  window.dispatchEvent(new CustomEvent(CHAT_TOOL_EVENT, { detail: { tool } }));
}
