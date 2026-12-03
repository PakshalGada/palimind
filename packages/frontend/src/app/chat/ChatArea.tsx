import { useRef, useEffect, useMemo, useState, useCallback, memo } from 'react';
import { useApp } from '../../AppContext';
import { useUserName } from '../../hooks/useUserName';
import { getGreeting } from '../../utils/greeting';
import { api } from '../../api';
import { useBookmarks } from '../../hooks/useBookmarks';
import IndexingProgress from './IndexingProgress';
import InputArea from './InputArea';
import ArtifactAnswerBlock from './ArtifactAnswerBlock';
import MessageAttachments from '../../features/chat/MessageAttachments';
import FollowUpChips from '../../features/chat/FollowUpChips';
import MessageActions from './MessageActions';
import MessageContent from './MessageContent';
import ChatToolsHost from '../../features/chat/ChatToolsHost';
import { openChatTool } from '../../features/chat/chatTools';
import { AppIcon } from '../../ui/AppIcon';
import BrandMark from '../../ui/BrandMark';
import { useConfirm } from '../ConfirmDialog';
import { speech, useSpeech } from '../../utils/speech';
import { getVoice } from '../../utils/voicePrefs';
import type { BranchChild } from '../../types';
import { parseArtifacts, shouldAutoOpenArtifact, type Artifact } from '../../utils/artifacts';
import { saveToVault } from '../../utils/artifactVault';
import { exportConversation, type ConversationExportFormat } from '../../utils/conversationExport';
import { useChatStreamContext } from '../../stream/context';
import StreamingTurn from '../../stream/StreamingTurn';
import { streamBelongsTo } from '../../stream/reducer';
import { HistoryActivity } from '@/app/activity/shell/HistoryActivity';
import { SourcesPanel } from '@/app/sources/SourcesPanel';
import { isTerminal } from '@/app/activity/model';
import { persistActivity } from '@/app/activity/store';
import type { ActivityMode } from '../../AppContext';
import type { CitationPayload, ChatAttachment } from '../../types';
import { resolveScope } from '../../lib/scope';

const MISSING_QUOTE = {
  author: 'Message',
  content: 'Quoted message is not on this branch.',
};

interface ChatMessage {
  id?: number;
  role: string;
  content: string;
  sources?: string[];
  citations?: CitationPayload;
  suggestions?: string[];
  attachments?: ChatAttachment[];
  /** Message id this turn quotes (main chat reply). */
  reply_to?: number;
}

export default function ChatArea() {
  const {
    sessions,
    activeSessionId,
    activeView,
    activeProjectId,
    isGenerating,
    selectedAgentId,
    chatMode,
    llmSubMode,
    setSessions,
    setActiveSessionId,
    refreshSessions,
    addToast,
    openArtifact,
    addChatMemory,
    pinnedContext,
    pinContext,
    unpinContext,
  } = useApp();
  const confirm = useConfirm();
  const pinnedIds = useMemo(
    () => new Set(pinnedContext.map((item) => item.id)),
    [pinnedContext],
  );
  const messagesRef = useRef<HTMLDivElement>(null);
  const [scrollbarVisible, setScrollbarVisible] = useState(false);
  const { state: streamState, activityStore } = useChatStreamContext();
  const persistedKey = useRef('');
  const finalRunRef = useRef('');

  const currentSess = sessions.find(s => s.id === activeSessionId);
  // A live turn belongs to the session it was started from (or, for a new
  // chat, the one the server reports in its first `session` event).
  const isStreaming = streamBelongsTo(streamState, activeSessionId);
  const isEmpty =
    !isStreaming && (!currentSess || !currentSess.messages || currentSess.messages.length === 0);

  // Remember the run that just settled, before the stream state resets.
  useEffect(() => {
    if (streamState.status === 'idle') return;
    const act = activityStore.getState();
    if (act && isTerminal(act.status)) finalRunRef.current = act.runId;
  }, [streamState.status, activityStore, streamState.revision]);

  // Persist the settled run once the refreshed session exists. This also
  // covers first messages, whose session id is only assigned by the backend.
  useEffect(() => {
    if (!activeSessionId || !finalRunRef.current) return;
    if (streamState.sessionId !== null && streamState.sessionId !== activeSessionId) return;
    const act = activityStore.getState();
    if (!act || act.runId !== finalRunRef.current) return;
    const messages = currentSess?.messages ?? [];
    const last = messages[messages.length - 1];
    if (!last || last.role === 'user') return;
    const index = messages.length - 1;
    const key = `${activeSessionId}:${index}:${act.runId}`;
    if (persistedKey.current === key) return;
    persistedKey.current = key;
    const reasoningText = activityStore.buffers.get('reasoning').getSnapshot().text;
    const persisted =
      act.reasoning && reasoningText
        ? { ...act, reasoning: { ...act.reasoning, text: reasoningText } }
        : act;
    persistActivity(activeSessionId, index, persisted);
    finalRunRef.current = '';
  }, [
    activeSessionId,
    currentSess?.messages,
    activityStore,
    streamState.sessionId,
    streamState.status,
  ]);

  const { isBookmarked, toggle: toggleBookmark } = useBookmarks(activeSessionId);

  // Onboarding step 4: persist that at least one question has been asked, so
  // the welcome checklist stays complete across restarts.
  useEffect(() => {
    if (!currentSess?.messages?.some(m => m.role === 'user')) return;
    try {
      localStorage.setItem('palimind:onboarding-asked', '1');
    } catch {
      // storage unavailable; the checklist falls back to probing sessions
    }
  }, [currentSess?.messages]);

  const scope = resolveScope(activeView, {
    agentId: selectedAgentId,
    projectId: activeProjectId,
  });

  // Global search jumps to a specific message: scroll it into view and
  // flash the bubble so it is easy to spot in a long thread.
  useEffect(() => {
    const onGoto = (event: Event) => {
      const detail = (
        event as CustomEvent<{ sessionId?: string; messageId?: number; messageIndex?: number }>
      ).detail;
      const messageId = detail?.messageId;
      const messageIndex = detail?.messageIndex;
      if (messageId == null && messageIndex == null) return;
      if (detail.sessionId && detail.sessionId !== activeSessionId) return;
      const timer = window.setTimeout(() => {
        const selector =
          messageId != null
            ? `[data-message-id="${messageId}"]`
            : `[data-message-index="${messageIndex}"]`;
        const el = messagesRef.current?.querySelector<HTMLElement>(selector);
        el?.scrollIntoView({ block: 'center', behavior: 'smooth' });
        el?.classList.add('message-flash');
        window.setTimeout(() => el?.classList.remove('message-flash'), 2400);
      }, 60);
      return () => window.clearTimeout(timer);
    };
    window.addEventListener('palimind:goto-message', onGoto);
    return () => window.removeEventListener('palimind:goto-message', onGoto);
  }, [activeSessionId]);

  const activityMode: ActivityMode =
    activeView === 'agents'
      ? 'agent'
      : chatMode === 'ask' || chatMode === 'do'
        ? 'document'
        : llmSubMode === 'moe'
          ? 'moe'
          : llmSubMode === 'deep_research'
            ? 'deep_research'
            : 'llm';

  const applySessions = useCallback(
    (data: { sessions?: unknown[]; active_session_id?: string; error?: string }) => {
      if (data.error) {
        addToast(data.error);
        return;
      }
      if (data.sessions) setSessions(data.sessions as typeof sessions);
      if (data.active_session_id) setActiveSessionId(data.active_session_id);
    },
    [addToast, setSessions, setActiveSessionId],
  );

  const triggerRegenerate = useCallback(
    async (
      userContent: string,
      options: { branchFrom?: number; suppressUserEcho?: boolean } = {},
    ) => {
      window.dispatchEvent(
        new CustomEvent('palimind:regenerate-message', {
          detail: { content: userContent, ...options },
        }),
      );
    },
    [],
  );

  /**
   * Fence artifacts are addressed by position (`fence-<msgIndex>-<n>`), so a
   * regenerate or edit-and-resend replaces them in place and the previous
   * content would be unrecoverable. Snapshot every artifact of the messages
   * about to be truncated into the local vault (keyed by session, the same
   * scheme the artifact panel uses) before the overwrite happens.
   */
  const snapshotArtifactsBeforeTruncate = useCallback(
    (messages: ChatMessage[] | undefined, dropFromIndex: number, sessionId: string | null) => {
      if (!messages || !sessionId) return;
      for (let i = Math.max(0, dropFromIndex); i < messages.length; i++) {
        const msg = messages[i];
        if (msg.role === 'user') continue;
        for (const artifact of parseArtifacts(msg.content, i)) {
          void saveToVault(
            {
              id: `${sessionId}:${artifact.id}`,
              type: artifact.type,
              language: artifact.language,
              title: artifact.title,
              content: artifact.content,
            },
            'Snapshot before regeneration',
          ).catch(() => undefined);
        }
      }
    },
    [],
  );

  const handleRegenerate = useCallback(
    async (index: number) => {
      if (!currentSess || !activeSessionId) return;
      // Truncating mid-stream would drop the reply while the resend is
      // refused by the composer (it ignores sends while generating).
      if (isGenerating) {
        addToast('Wait for the current response to finish.');
        return;
      }
      const messages = currentSess.messages;
      let userIndex = -1;
      for (let i = index - 1; i >= 0; i--) {
        if (messages[i].role === 'user') {
          userIndex = i;
          break;
        }
      }
      if (userIndex === -1) {
        addToast('No prompt found to regenerate from.');
        return;
      }
      const userMsg = messages[userIndex];

      // Chat turns can keep the previous answer as a sibling branch: show the
      // path up to the prompt, then ask the backend to append a new answer
      // under that same prompt. Nothing is deleted.
      if (activeView === 'chat' && chatMode === 'llm' && userMsg.id != null) {
        try {
          const switched = await api.sessions.switchBranch(
            activeSessionId,
            userMsg.id,
            scope,
          );
          if (switched.error) {
            addToast(switched.error);
            return;
          }
          applySessions(switched);
          await triggerRegenerate(userMsg.content, {
            branchFrom: userMsg.id,
            suppressUserEcho: true,
          });
        } catch {
          addToast('Could not start a new answer branch.');
        }
        return;
      }

      const ok = await confirm(
        'Regenerating here replaces this answer and everything after it. Continue?',
        { title: 'Regenerate response', confirmLabel: 'Regenerate', danger: true },
      );
      if (!ok) return;

      snapshotArtifactsBeforeTruncate(messages, userIndex, activeSessionId);
      try {
        const data = await api.sessions.truncate(activeSessionId, userIndex, scope);
        applySessions(data);
        await refreshSessions();
        await triggerRegenerate(userMsg.content);
      } catch {
        addToast('Could not regenerate response.');
      }
    },
    [currentSess, activeSessionId, isGenerating, scope, addToast, applySessions, refreshSessions, triggerRegenerate, snapshotArtifactsBeforeTruncate, activeView, chatMode, confirm],
  );

  const handleSaveEdit = useCallback(
    async (index: number, content: string) => {
      if (!activeSessionId) return;
      if (isGenerating) {
        addToast('Wait for the current response to finish.');
        return;
      }
      const trimmed = content.trim();
      if (!trimmed) {
        addToast('Message cannot be empty.');
        return;
      }
      const messages = currentSess?.messages ?? [];
      const parent = index > 0 ? messages[index - 1] : undefined;

      // An edit is a new branch under the previous message, so the old prompt
      // and answer stay switchable instead of being truncated.
      if (parent?.id != null) {
        try {
          const switched = await api.sessions.switchBranch(activeSessionId, parent.id, scope);
          if (switched.error) {
            addToast(switched.error);
            return;
          }
          applySessions(switched);
          await triggerRegenerate(trimmed);
        } catch {
          addToast('Could not start an edited branch.');
        }
        return;
      }

      const ok = await confirm(
        'Editing the first message replaces the rest of this conversation. Continue?',
        { title: 'Edit message', confirmLabel: 'Replace', danger: true },
      );
      if (!ok) return;

      snapshotArtifactsBeforeTruncate(messages, index, activeSessionId);
      try {
        const data = await api.sessions.truncate(activeSessionId, index, scope);
        applySessions(data);
        await refreshSessions();
        await triggerRegenerate(trimmed);
      } catch {
        addToast('Could not edit message.');
      }
    },
    [activeSessionId, isGenerating, scope, addToast, applySessions, refreshSessions, triggerRegenerate, snapshotArtifactsBeforeTruncate, currentSess?.messages, confirm],
  );

  const handleRemember = useCallback(
    (content: string) => {
      addChatMemory(content.slice(0, 500));
      addToast('Added to chat memory', {
        tone: 'success',
        action: { label: 'View', onClick: () => openChatTool('memory') },
      });
    },
    [addChatMemory, addToast],
  );

  const handlePin = useCallback(
    (msg: ChatMessage, index: number) => {
      if (!activeSessionId) return;
      const id = `msg:${activeSessionId}:${msg.id ?? index}`;
      if (pinnedIds.has(id)) {
        unpinContext(id);
        addToast('Removed from chat context', { tone: 'info' });
        return;
      }
      pinContext({
        id,
        kind: 'message',
        title:
          msg.content.replace(/^#+\s*/, '').split('\n')[0].slice(0, 90) || 'Pinned message',
        content: msg.content,
      });
      addToast('Pinned to chat context', {
        tone: 'success',
        action: { label: 'View', onClick: () => openChatTool('context') },
      });
    },
    [activeSessionId, pinnedIds, pinContext, unpinContext, addToast],
  );

  const handleUseArtifactContext = useCallback(
    (artifact: Artifact) => {
      if (!activeSessionId) return;
      const id = `${activeSessionId}:${artifact.id}`;
      if (pinnedIds.has(id)) {
        addToast('That artifact is already in context.', { tone: 'info' });
        return;
      }
      pinContext({
        id,
        kind: 'artifact',
        title: artifact.title,
        content: artifact.content,
      });
      addToast('Artifact added to context', {
        tone: 'success',
        action: { label: 'View', onClick: () => openChatTool('context') },
      });
    },
    [activeSessionId, pinnedIds, pinContext, addToast],
  );

  const handleReply = useCallback((msg: ChatMessage) => {
    window.dispatchEvent(
      new CustomEvent('palimind:agent-reply', {
        detail: {
          messageId: msg.id,
          author: msg.role === 'user' ? 'You' : 'Assistant',
          content: msg.content,
        },
      }),
    );
  }, []);

  const handleDelete = useCallback(
    async (index: number) => {
      if (!activeSessionId) return;
      try {
        const data = await api.sessions.deleteMessage(activeSessionId, index, scope);
        applySessions(data);
        await refreshSessions();
        addToast('Message deleted');
      } catch {
        addToast('Could not delete message.');
      }
    },
    [activeSessionId, scope, addToast, applySessions, refreshSessions],
  );

  /**
   * Fork from a message: the composer arms for a new direction and the next
   * send becomes the first message of a new branch (the old path stays
   * switchable at the fork point).
   */
  const handleFork = useCallback(
    (index: number) => {
      if (!activeSessionId) return;
      if (isGenerating) {
        addToast('Wait for the current response to finish.');
        return;
      }
      const msg = currentSess?.messages?.[index];
      if (!msg?.id) return;
      window.dispatchEvent(
        new CustomEvent('palimind:fork-armed', {
          detail: { sessionId: activeSessionId, messageId: msg.id },
        }),
      );
      addToast('Type the new direction — your next message starts a branch.');
    },
    [activeSessionId, currentSess?.messages, isGenerating, addToast],
  );

  const handleSwitchBranch = useCallback(
    async (leafId: number) => {
      if (!activeSessionId) return;
      try {
        const data = await api.sessions.switchBranch(activeSessionId, leafId, scope);
        applySessions(data);
        await refreshSessions();
      } catch {
        addToast('Could not switch branch.');
      }
    },
    [activeSessionId, scope, addToast, applySessions, refreshSessions],
  );

  const handleShare = useCallback(
    (format: ConversationExportFormat | 'copy' = 'copy') => {
      if (!currentSess?.messages?.length) {
        addToast('Nothing to share yet.');
        return;
      }
      const conversation = {
        title: currentSess.name || 'Conversation',
        createdAt: currentSess.created_at,
        messages: currentSess.messages,
      };
      if (format === 'copy') {
        const transcript = currentSess.messages
          .map((m) => `${m.role === 'user' ? 'You' : 'Assistant'}:\n${m.content}`)
          .join('\n\n---\n\n');
        navigator.clipboard
          .writeText(transcript)
          .then(() => addToast('Conversation transcript copied to clipboard'))
          .catch(() => addToast('Could not access the clipboard'));
        return;
      }
      const label = format === 'md' ? 'Markdown' : format === 'pdf' ? 'PDF' : 'Word';
      exportConversation(conversation, format)
        .then((filename) => addToast(`Exported as ${label}: ${filename}`, { tone: 'success' }))
        .catch((error: unknown) =>
          addToast(
            `Export failed: ${error instanceof Error ? error.message : 'unknown error'}`,
            { tone: 'error' },
          ),
        );
    },
    [currentSess, addToast],
  );

  // Track whether the user is pinned to the bottom of the conversation.
  // We only auto-scroll when they're already near the bottom so that
  // scrolling up to read earlier messages isn't interrupted by background
  // session refreshes.
  const pinnedToBottom = useRef(true);
  const [atBottom, setAtBottom] = useState(true);
  const [hasNewMessages, setHasNewMessages] = useState(false);
  const [announcement, setAnnouncement] = useState('');

  const handleScroll = () => {
    const el = messagesRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const next = distanceFromBottom < 80;
    pinnedToBottom.current = next;
    setAtBottom(next);
    if (next) setHasNewMessages(false);
  };

  const scrollToLatest = () => {
    const el = messagesRef.current;
    if (el) el.scrollTop = el.scrollHeight;
    pinnedToBottom.current = true;
    setAtBottom(true);
    setHasNewMessages(false);
  };

  // Use message count + last message content as dependency instead of array reference
  // This prevents unnecessary scroll resets when the array reference changes but content hasn't
  const messagesKey = useMemo(() => {
    if (!currentSess?.messages || currentSess.messages.length === 0) return 'empty';
    const lastMsg = currentSess.messages[currentSess.messages.length - 1];
    return `${currentSess.messages.length}-${lastMsg?.content?.length || 0}`;
  }, [currentSess?.messages]);

  // Opening a conversation or sending a new prompt always jumps to the end,
  // even if the user had scrolled up in the previous view.
  useEffect(() => {
    pinnedToBottom.current = true;
    setAtBottom(true);
    setHasNewMessages(false);
  }, [activeSessionId, streamState.startedAt]);

  useEffect(() => {
    const el = messagesRef.current;
    if (!el) return;
    if (pinnedToBottom.current) {
      el.scrollTop = el.scrollHeight;
      setHasNewMessages(false);
    } else if (streamState.status === 'streaming') {
      setHasNewMessages(true);
    }
  }, [messagesKey, streamState.revision, streamState.status, activeSessionId]);

  // Announce only the outcome, never the streamed text itself.
  useEffect(() => {
    if (streamState.status === 'error') setAnnouncement('Response failed.');
    else if (streamState.status === 'done') setAnnouncement('Response complete.');
    else if (streamState.status === 'streaming') setAnnouncement('');
  }, [streamState.status]);

  const quotes = useMemo(() => {
    const map = new Map<number, { author: string; content: string }>();
    for (const message of currentSess?.messages ?? []) {
      if (message.id != null) {
        map.set(message.id, {
          author: message.role === 'user' ? 'You' : 'Assistant',
          content: message.content,
        });
      }
    }
    return map;
  }, [currentSess?.messages]);

  const showScrollbarNearEdge = (event: React.MouseEvent<HTMLElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    setScrollbarVisible(event.clientX >= rect.right - 28);
  };

  return (
    <main
      className="chat-area"
      id="main-area"
      onMouseMove={showScrollbarNearEdge}
      onMouseLeave={() => setScrollbarVisible(false)}
    >
      <div id="chat-interface" className={`chat-interface${isEmpty ? ' empty-chat' : ''}`} aria-busy={isStreaming}>
        {activeView !== 'chat' && activeView !== 'agents' && <IndexingProgress />}

        <div
          id="messages-scroll-area"
          className={`messages${scrollbarVisible ? ' is-scrollbar-visible' : ''}`}
          ref={messagesRef}
          onScroll={handleScroll}
          role="region"
          aria-label="Conversation"
          tabIndex={0}
        >
          {!isEmpty &&
            currentSess?.messages?.map((msg, i) => {
              return (
                <MessageComponent
                  key={msg.id ?? `${i}-${msg.role}`}
                  msg={msg}
                  index={i}
                  bookmarked={isBookmarked(msg)}
                  pinned={
                    activeSessionId
                      ? pinnedIds.has(`msg:${activeSessionId}:${msg.id ?? i}`)
                      : false
                  }
                  branchOptions={currentSess?.branches?.[String(msg.id ?? '')]}
                  onSwitchBranch={handleSwitchBranch}
                  onFork={handleFork}
                  onRegenerate={handleRegenerate}
                  onSaveEdit={handleSaveEdit}
                  onDelete={handleDelete}
                  onShare={handleShare}
                  onOpenArtifact={openArtifact}
                  onToggleBookmark={toggleBookmark}
                  onRemember={handleRemember}
                  onPin={handlePin}
                  onUseArtifactContext={handleUseArtifactContext}
                  onReply={handleReply}
                  replyTo={
                    msg.reply_to != null
                      ? quotes.get(msg.reply_to) ?? MISSING_QUOTE
                      : undefined
                  }
                  activityMode={activityMode}
                  sessionId={activeSessionId}
                  showFollowUps={!isStreaming && i === (currentSess?.messages?.length ?? 0) - 1}
                />
              );
            })}
          <StreamingTurn activeSessionId={activeSessionId} />
        </div>

        {!isEmpty && !atBottom && (
          <button
            type="button"
            className={`scroll-latest${hasNewMessages ? ' is-new' : ''}`}
            onClick={scrollToLatest}
          >
            <AppIcon name="chevron-down" size={14} />
            {hasNewMessages ? 'New messages' : 'Jump to latest'}
          </button>
        )}

        {isEmpty && <ChatHero />}
        <InputArea />
        <ChatToolsHost />
        <div className="visually-hidden" role="status" aria-live="polite">
          {announcement}
        </div>
      </div>
    </main>
  );
}

function ChatHero() {
  const name = useUserName();
  const greeting = useMemo(() => getGreeting(name), [name]);
  const { activeView, activeField, activeProjectId, chatMode } = useApp();
  const [files, setFiles] = useState(0);
  const [entities, setEntities] = useState<string[]>([]);
  const [types, setTypes] = useState<string[]>([]);

  const isKnowledge = activeView === 'knowledge';
  const scope = activeProjectId ? `project:${activeProjectId}` : 'field';

  useEffect(() => {
    if (!isKnowledge) return;
    let cancelled = false;
    void api.document
      .stats(scope)
      .then((data) => {
        if (cancelled || data.error) return;
        setFiles(data.files || 0);
        setEntities((data.entities || []).slice(0, 3).map((item) => item.entity));
        setTypes((data.types || []).slice(0, 2).map((item) => item.type));
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [isKnowledge, scope, activeField]);

  const applyPrompt = (text: string) => {
    window.dispatchEvent(new CustomEvent('palimind:prefill-composer', { detail: { text } }));
  };

  if (!isKnowledge) {
    return (
      <div className="chat-hero">
        <BrandMark size={52} className="chat-hero__mark" />
        <h1 className="chat-hero-title">{greeting}</h1>
      </div>
    );
  }

  const askSuggestions = [
    files ? 'Summarize the key points in this space' : 'What can I ask about this space?',
    entities[0] ? `What does this space say about ${entities[0]}?` : 'What are the main themes?',
    types[0] ? `What are the takeaways from the ${types[0]} files?` : 'Compare the most relevant documents',
    'What changed recently?',
  ];
  const doSuggestions = [
    '/notes Summarize this space',
    '/brief What are the key risks and open questions?',
    '/timeline Build a timeline of events',
    '/compare Compare the two most relevant documents',
  ];
  const suggestions = chatMode === 'do' ? doSuggestions : askSuggestions;

  return (
    <div className="chat-hero chat-hero--knowledge">
      <BrandMark size={40} className="chat-hero__mark" />
      <span className="chat-hero__eyebrow">
        {chatMode === 'do' ? 'Do from this space' : 'Ask this space'}
      </span>
      <h1 className="chat-hero-title">
        {chatMode === 'do' ? 'What should I make?' : 'What do you want to know?'}
      </h1>
      <p className="chat-hero__sub">
        {chatMode === 'do'
          ? 'Create notes, a brief, a timeline or a document from the sources in this space.'
          : files
            ? `Answers are grounded in ${files} indexed file${files === 1 ? '' : 's'}, with citations.`
            : 'Connect a folder or save a source, then ask questions with citations.'}
      </p>
      <div className="chat-hero__suggestions" aria-label="Suggested prompts">
        {suggestions.map((suggestion) => (
          <button
            key={suggestion}
            type="button"
            className="chat-hero__suggestion"
            onClick={() => applyPrompt(suggestion)}
          >
            {suggestion}
          </button>
        ))}
      </div>
    </div>
  );
}

interface MessageComponentProps {
  msg: ChatMessage;
  index: number;
  bookmarked: boolean;
  pinned?: boolean;
  /** Alternative continuations hanging off this message (branch switcher). */
  branchOptions?: BranchChild[];
  onSwitchBranch: (leafId: number) => void;
  onFork: (index: number) => void;
  onRegenerate: (index: number) => void;
  onSaveEdit: (index: number, content: string) => void;
  onDelete: (index: number) => void;
  onShare: (format?: ConversationExportFormat | 'copy') => void;
  onOpenArtifact: (artifactId: string) => void;
  onToggleBookmark: (msg: ChatMessage) => void;
  onRemember: (content: string) => void;
  onPin: (msg: ChatMessage, index: number) => void;
  onUseArtifactContext: (artifact: Artifact) => void;
  onReply?: (msg: ChatMessage) => void;
  /** The quoted message shown above a user turn, when this is a reply. */
  replyTo?: { author: string; content: string };
  activityMode: ActivityMode;
  sessionId: string | null;
  showFollowUps?: boolean;
}

function HistoryGrounding({ citations }: { citations: CitationPayload }) {
  const sources = citations.sources || [];
  const files = new Set(sources.map((source) => source.file).filter(Boolean));
  const coverage = Math.round((citations.coverage || 0) * 100);
  if (!sources.length) return null;
  return (
    <div className="ask-grounding">
      <span className="ask-grounding__summary">
        Grounded in {sources.length} source{sources.length === 1 ? '' : 's'}
        {files.size ? ` · ${files.size} file${files.size === 1 ? '' : 's'}` : ''}
        {coverage ? ` · ${coverage}% coverage` : ''}
      </span>
      <details className="ask-grounding__details">
        <summary>Sources</summary>
        <ul>
          {sources.slice(0, 8).map((source) => (
            <li key={`${source.marker}-${source.file}`}>
              <span title={source.file}>
                {source.title || source.file.split('/').pop()}
                {source.section ? ` → ${source.section}` : ''}
              </span>
              <button
                type="button"
                className="knowledge-link"
                onClick={() => {
                  if (source.source_id) {
                    window.dispatchEvent(
                      new CustomEvent('palimind:open-source', {
                        detail: { sourceId: source.source_id },
                      }),
                    );
                  } else if (source.file) {
                    window.dispatchEvent(
                      new CustomEvent('palimind:open-knowledge-source', {
                        detail: { path: source.file },
                      }),
                    );
                  }
                }}
              >
                open
              </button>
              {source.url ? (
                <a href={source.url} target="_blank" rel="noreferrer">
                  original
                </a>
              ) : null}
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}

const MessageComponent = memo(function MessageComponent({
  msg,
  index,
  bookmarked,
  pinned = false,
  branchOptions,
  onSwitchBranch,
  onFork,
  onRegenerate,
  onSaveEdit,
  onDelete,
  onShare,
  onOpenArtifact,
  onToggleBookmark,
  onRemember,
  onPin,
  onUseArtifactContext,
  onReply,
  replyTo,
  activityMode,
  sessionId,
  showFollowUps = false,
}: MessageComponentProps) {
  const isUser = msg.role === 'user';
  const { activeView } = useApp();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(msg.content);

  useEffect(() => {
    setDraft(msg.content);
  }, [msg.content]);

  const historySources = !isUser ? msg.sources ?? [] : [];
  const speechState = useSpeech();
  const messageKey = `msg:${sessionId ?? ''}:${msg.id ?? `i${index}`}`;
  const speaking = speechState.messageId === messageKey && speechState.status !== 'idle';
  const speakLoading = speechState.messageId === messageKey && speechState.status === 'loading';
  const onSpeak =
    !isUser && msg.content.trim()
      ? () => speech.toggle(messageKey, msg.content, getVoice())
      : undefined;
  const artifacts = useMemo(
    () =>
      isUser
        ? []
        : parseArtifacts(msg.content, index).filter((artifact) =>
            shouldAutoOpenArtifact(artifact),
          ),
    [isUser, msg.content, index],
  );

  if (editing) {
    const save = () => {
      setEditing(false);
      onSaveEdit(index, draft);
    };
    return (
      <div className="message user-message">
        <div className="message-wrapper">
          <div className="message-edit">
            <textarea
              value={draft}
              autoFocus
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  e.preventDefault();
                  setDraft(msg.content);
                  setEditing(false);
                } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                  e.preventDefault();
                  save();
                }
              }}
            />
            <div className="message-edit-actions">
              <button type="button" className="ui-btn ui-btn--primary" onClick={save}>
                Save &amp; resend
              </button>
              <button
                type="button"
                className="ui-btn"
                onClick={() => {
                  setDraft(msg.content);
                  setEditing(false);
                }}
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div
      className={`message ${isUser ? 'user-message' : 'system-message'} history-message`}
      data-message-id={msg.id}
      data-message-index={index}
    >
      <div className="message-wrapper">
        {!isUser && (
          <HistoryActivity
            sessionId={sessionId}
            messageIndex={index}
            mode={activityMode}
            citations={msg.citations}
          />
        )}
        {isUser && replyTo && (
          <div className="message-reply-quote">
            <span className="message-reply-quote__author">{replyTo.author}</span>
            <span className="message-reply-quote__text">
              {replyTo.content.replace(/\s+/g, ' ').slice(0, 180)}
            </span>
          </div>
        )}
        {isUser && msg.attachments && msg.attachments.length > 0 && (
          <MessageAttachments attachments={msg.attachments} />
        )}
        {artifacts.length > 0 ? (
          <ArtifactAnswerBlock
            artifacts={artifacts}
            onOpen={onOpenArtifact}
            onUseContext={onUseArtifactContext}
          />
        ) : (
          <>
            <MessageContent
              content={msg.content}
              citations={msg.citations}
              messageIndex={isUser ? undefined : index}
              commandChip={isUser}
              onOpenArtifact={onOpenArtifact}
            />
            {!isUser && (
              <SourcesPanel citations={msg.citations} legacySources={historySources} />
            )}
            {!isUser && activeView === 'knowledge' && msg.citations ? (
              <HistoryGrounding citations={msg.citations} />
            ) : null}
          </>
        )}
        <MessageActions
          content={msg.content}
          isUser={isUser}
          bookmarked={bookmarked}
          pinned={pinned}
          onRegenerate={!isUser ? () => onRegenerate(index) : undefined}
          onEdit={isUser ? () => setEditing(true) : undefined}
          onSpeak={onSpeak}
          speaking={speaking}
          speakLoading={speakLoading}
          onFork={msg.id ? () => onFork(index) : undefined}
          onDelete={() => onDelete(index)}
          onShare={onShare}
          onToggleBookmark={() => onToggleBookmark(msg)}
          onRemember={() => onRemember(msg.content)}
          onPin={() => onPin(msg, index)}
          onReply={msg.id != null && onReply ? () => onReply(msg) : undefined}
          conversationShare
        />
        {showFollowUps && !isUser && (
          <FollowUpChips
            suggestions={msg.suggestions}
            artifacts={artifacts}
            onOpenArtifact={onOpenArtifact}
          />
        )}
        {branchOptions && branchOptions.length > 0 && (
          <BranchSwitcher options={branchOptions} onSwitch={onSwitchBranch} />
        )}
      </div>
    </div>
  );
});

/**
 * Branch switcher under a fork point: cycles between the continuations that
 * hang off this message (the active one is the visible transcript).
 */
function BranchSwitcher({
  options,
  onSwitch,
}: {
  options: BranchChild[];
  onSwitch: (leafId: number) => void;
}) {
  const [busy, setBusy] = useState<number | null>(null);
  const activeIndex = Math.max(
    0,
    options.findIndex((option) => option.active),
  );
  const go = (delta: number) => {
    const next = (activeIndex + delta + options.length) % options.length;
    const option = options[next];
    if (!option || option.active) return;
    setBusy(option.leaf_id);
    Promise.resolve(onSwitch(option.leaf_id)).finally(() => setBusy(null));
  };
  return (
    <div className="branch-switcher" role="group" aria-label="Conversation branches">
      <button
        type="button"
        className="branch-switcher__btn"
        aria-label="Previous branch"
        disabled={options.length < 2 || busy !== null}
        onClick={() => go(-1)}
      >
        ‹
      </button>
      <span className="branch-switcher__label">
        {activeIndex + 1} / {options.length}
      </span>
      <button
        type="button"
        className="branch-switcher__btn"
        aria-label="Next branch"
        disabled={options.length < 2 || busy !== null}
        onClick={() => go(1)}
      >
        ›
      </button>
      <span className="branch-switcher__hint">branch</span>
    </div>
  );
}