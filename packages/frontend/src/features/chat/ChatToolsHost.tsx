import { lazy, Suspense, useEffect, useState } from 'react';
import { useCommandHandlers } from '../../commands/useCommand';
import { CHAT_TOOL_EVENT, type ChatTool } from './chatTools';

// Lazily loaded so the chat surface does not pay for the trust/audit bundle on
// first paint. Each dialog only mounts while it is the active tool.
const ChatContextManager = lazy(() => import('./ChatContextManager'));
const ChatMemoryDialog = lazy(() => import('./ChatMemoryDialog'));
const ChatContinuityDialog = lazy(() => import('./ChatContinuityDialog'));
const ChatSearchDialog = lazy(() => import('./ChatSearchDialog'));
const ChatTrustDialog = lazy(() => import('./ChatTrustDialog'));
const ChatModelDialog = lazy(() => import('./ChatModelDialog'));
const ChatShareDialog = lazy(() => import('./ChatShareDialog'));
const ChatResearchDialog = lazy(() => import('./ChatResearchDialog'));

/**
 * Hosts the chat tool dialogs and registers their command-palette entries.
 * Mounted by `ChatArea`, so the commands (and Mod+F find-in-chat) are only
 * available while a conversation surface is on screen.
 */
export default function ChatToolsHost() {
  const [tool, setTool] = useState<ChatTool | null>(null);

  useEffect(() => {
    const onOpen = (event: Event) => {
      const next = (event as CustomEvent<{ tool?: ChatTool }>).detail?.tool;
      if (next) setTool(next);
    };
    window.addEventListener(CHAT_TOOL_EVENT, onOpen);
    return () => window.removeEventListener(CHAT_TOOL_EVENT, onOpen);
  }, []);

  useCommandHandlers({
    'chat.context': () => setTool('context'),
    'chat.memory': () => setTool('memory'),
    'chat.continuity': () => setTool('continuity'),
    'chat.find': () => setTool('search'),
    'chat.trust': () => setTool('trust'),
    'chat.model': () => setTool('model'),
    'chat.export-bundle': () => setTool('share'),
    'chat.research': () => setTool('research'),
  });

  const close = () => setTool(null);

  return (
    <Suspense fallback={null}>
      {tool === 'context' && <ChatContextManager open onClose={close} />}
      {tool === 'memory' && <ChatMemoryDialog open onClose={close} />}
      {tool === 'continuity' && <ChatContinuityDialog open onClose={close} />}
      {tool === 'search' && <ChatSearchDialog open onClose={close} />}
      {tool === 'trust' && <ChatTrustDialog open onClose={close} />}
      {tool === 'model' && <ChatModelDialog open onClose={close} />}
      {tool === 'share' && <ChatShareDialog open onClose={close} />}
      {tool === 'research' && <ChatResearchDialog open onClose={close} />}
    </Suspense>
  );
}
