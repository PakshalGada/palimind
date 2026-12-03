import { useEffect, useRef, useState } from 'react';
import { useConfirm } from '../ConfirmDialog';
import { Spinner } from '../../ui/Spinner';
import { AppIcon } from '../../ui/AppIcon';
import { api } from '../../api';
import { saveToVault } from '../../utils/artifactVault';
import { openChatTool } from '../../features/chat/chatTools';
import './MessageActions.css';

export interface MessageActionsProps {
  content: string;
  isUser: boolean;
  bookmarked: boolean;
  /** True when this message is already pinned to the chat context. */
  pinned?: boolean;
  /** Regenerate the reply (assistant messages only). */
  onRegenerate?: () => void;
  /** Enter inline edit mode (user messages only). */
  onEdit?: () => void;
  /** Speak / stop the message (assistant messages only). */
  onSpeak?: () => void;
  /** True while this message is being synthesized or played back. */
  speaking?: boolean;
  /** True while the WAV chunks are still being synthesized. */
  speakLoading?: boolean;
  /** Start a new conversation branch from this message. */
  onFork?: () => void;
  onDelete: () => void;
  /** Share the conversation: 'copy' (transcript) or a file export format. */
  onShare: (format?: 'copy' | 'md' | 'pdf' | 'docx') => void;
  onToggleBookmark: () => void;
  /** Pin or unpin this message from the chat context. */
  onPin?: () => void;
  /** Add the answer to local chat memory. */
  onRemember?: () => void;
  /** Quote this message in the composer. */
  onReply?: () => void;
  /** Show whole-conversation export actions (main chat, not agent messages). */
  conversationShare?: boolean;
}

function toPlainText(md: string): string {
  return md
    .replace(/```[\s\S]*?```/g, (block) => block.replace(/```[^\n]*\n?/g, '').replace(/```/g, ''))
    .replace(/`([^`]+)`/g, '$1')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/^>\s?/gm, '')
    .replace(/[*_~]/g, '')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

function extractCode(md: string): string {
  const blocks = [...md.matchAll(/```[^\n]*\n?([\s\S]*?)```/g)].map((m) => m[1].trim());
  return blocks.length ? blocks.join('\n\n') : md;
}

function messageUrls(md: string): string[] {
  const urls = new Set<string>();
  for (const match of md.matchAll(/https?:\/\/[^\s)\]"'<>]+/g)) {
    urls.add(match[0].replace(/[.,;:]+$/, ''));
  }
  return [...urls];
}

function answerTitle(md: string): string {
  const line = md
    .split('\n')
    .map((item) => item.replace(/^#+\s*/, '').trim())
    .find(Boolean);
  return (line || 'Saved answer').slice(0, 100);
}

async function saveAnswer(md: string): Promise<void> {
  if (!md.trim()) return;
  await api.capture.note({
    text: md,
    title: answerTitle(md),
    tags: ['chat-answer'],
  });
  window.dispatchEvent(new CustomEvent('palimind:sources-changed'));
}

async function saveLinks(md: string): Promise<number> {
  const urls = messageUrls(md);
  if (!urls.length) return 0;
  const data = await api.capture.sources({ urls, tags: ['chat-links'] });
  if (!data.error) window.dispatchEvent(new CustomEvent('palimind:sources-changed'));
  return data.sources?.length ?? 0;
}

/**
 * Message actions are deliberately split into two tiers: the three actions
 * people use most (copy, retry/edit, more) stay visible, and everything else
 * lives in one keyboard-navigable menu. The row appears on hover or focus and
 * is always visible on touch devices.
 */
export default function MessageActions({
  content,
  isUser,
  bookmarked,
  pinned = false,
  onRegenerate,
  onEdit,
  onSpeak,
  speaking,
  speakLoading,
  onFork,
  onDelete,
  onShare,
  onToggleBookmark,
  onPin,
  onRemember,
  onReply,
  conversationShare = false,
}: MessageActionsProps) {
  const confirm = useConfirm();
  const [menuOpen, setMenuOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [savedAnswer, setSavedAnswer] = useState(false);
  const [savedLinks, setSavedLinks] = useState(false);
  const [savedArtifact, setSavedArtifact] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [menuOpen]);

  useEffect(() => {
    if (!menuOpen) return;
    const frame = requestAnimationFrame(() => {
      menuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [menuOpen]);

  const flash = () => {
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1400);
  };

  const copy = (text: string) => {
    navigator.clipboard
      .writeText(text)
      .then(flash)
      .catch(() => {});
    setMenuOpen(false);
  };

  const run = (action: () => void) => {
    setMenuOpen(false);
    action();
  };

  const handleDelete = async () => {
    setMenuOpen(false);
    const ok = await confirm('Delete this message? This cannot be undone.', {
      title: 'Delete Message',
      confirmLabel: 'Delete',
      danger: true,
    });
    if (ok) onDelete();
  };

  const onMenuKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      setMenuOpen(false);
      triggerRef.current?.focus();
      return;
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    const items = Array.from(
      menuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? [],
    );
    if (items.length === 0) return;
    event.preventDefault();
    const current = items.indexOf(document.activeElement as HTMLButtonElement);
    let next = 0;
    if (event.key === 'End') next = items.length - 1;
    else if (event.key === 'ArrowDown') next = current < 0 ? 0 : (current + 1) % items.length;
    else if (event.key === 'ArrowUp') {
      next = current <= 0 ? items.length - 1 : current - 1;
    }
    items[next]?.focus();
  };

  return (
    <div className="msg-actions" role="toolbar" aria-label="Message actions">
      <button
        type="button"
        className="msg-action-btn"
        title={copied ? 'Copied' : 'Copy as Markdown'}
        aria-label={copied ? 'Copied' : 'Copy message as Markdown'}
        onClick={() => copy(content)}
      >
        {copied ? <AppIcon name="check" size={16} /> : <AppIcon name="copy" size={16} />}
      </button>

      {!isUser && onRegenerate && (
        <button
          type="button"
          className="msg-action-btn"
          title="Regenerate response"
          aria-label="Regenerate response"
          onClick={onRegenerate}
        >
          <AppIcon name="refresh" size={16} />
        </button>
      )}

      {isUser && onEdit && (
        <button
          type="button"
          className="msg-action-btn"
          title="Edit and resend"
          aria-label="Edit message"
          onClick={onEdit}
        >
          <AppIcon name="edit" size={16} />
        </button>
      )}

      <button
        ref={triggerRef}
        type="button"
        className={`msg-action-btn${menuOpen ? ' is-active' : ''}`}
        title="More actions"
        aria-label="More message actions"
        aria-haspopup="menu"
        aria-expanded={menuOpen}
        onClick={() => setMenuOpen((value) => !value)}
        onKeyDown={(event) => {
          if (event.key === 'ArrowDown') {
            event.preventDefault();
            setMenuOpen(true);
          }
        }}
      >
        <AppIcon name="more" size={16} />
      </button>

      {menuOpen && (
        <div
          ref={menuRef}
          className="msg-actions-menu"
          role="menu"
          aria-label="Message actions"
          onKeyDown={onMenuKeyDown}
        >
          {!isUser && onSpeak && (
            <button
              type="button"
              role="menuitem"
              className={speaking ? 'is-active' : ''}
              onClick={() => run(onSpeak)}
            >
              {speakLoading ? (
                <Spinner size={16} decorative />
              ) : (
                <AppIcon name={speaking ? 'stop' : 'volume'} size={16} />
              )}
              {speaking ? 'Stop playback' : 'Read aloud'}
            </button>
          )}

          {onReply && (
            <button type="button" role="menuitem" onClick={() => run(onReply)}>
              <AppIcon name="chat" size={16} />
              Reply
            </button>
          )}

          {onFork && (
            <button type="button" role="menuitem" onClick={() => run(onFork)}>
              <AppIcon name="fork" size={16} />
              Fork from here
            </button>
          )}

          <button type="button" role="menuitem" onClick={() => run(onToggleBookmark)}>
            <AppIcon name="bookmark" size={16} />
            {bookmarked ? 'Remove bookmark' : 'Bookmark'}
          </button>

          {onPin && (
            <button type="button" role="menuitem" onClick={() => run(onPin)}>
              <AppIcon name="pin" size={16} />
              {pinned ? 'Unpin from context' : 'Pin to context'}
            </button>
          )}

          {onRemember && (
            <button type="button" role="menuitem" onClick={() => run(onRemember)}>
              <AppIcon name="book" size={16} />
              Remember this answer
            </button>
          )}

          <div className="msg-actions-menu__sep" role="separator" />
          <div className="msg-actions-menu__label">Copy</div>
          <button type="button" role="menuitem" onClick={() => copy(content)}>
            <AppIcon name="copy" size={16} />
            Copy as Markdown
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => copy(toPlainText(content))}
          >
            <AppIcon name="copy" size={16} />
            Copy as plain text
          </button>
          {!isUser && (
            <button
              type="button"
              role="menuitem"
              onClick={() => copy(extractCode(content))}
            >
              <AppIcon name="code" size={16} />
              Copy code blocks
            </button>
          )}

          {conversationShare && (
            <>
              <div className="msg-actions-menu__sep" role="separator" />
              <div className="msg-actions-menu__label">Share</div>
              <button type="button" role="menuitem" onClick={() => run(() => onShare('copy'))}>
                <AppIcon name="share" size={16} />
                Copy transcript
              </button>
              <button type="button" role="menuitem" onClick={() => run(() => onShare('md'))}>
                <AppIcon name="download" size={16} />
                Export as Markdown
              </button>
              <button type="button" role="menuitem" onClick={() => run(() => onShare('pdf'))}>
                <AppIcon name="download" size={16} />
                Export as PDF
              </button>
              <button type="button" role="menuitem" onClick={() => run(() => onShare('docx'))}>
                <AppIcon name="download" size={16} />
                Export as Word
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => run(() => openChatTool('share'))}
              >
                <AppIcon name="package" size={16} />
                Export bundle
              </button>
            </>
          )}

          {!isUser && (
            <>
              <div className="msg-actions-menu__sep" role="separator" />
              <div className="msg-actions-menu__label">Save to knowledge</div>
              <button
                type="button"
                role="menuitem"
                onClick={() =>
                  run(() => {
                    void saveAnswer(content).then(() => setSavedAnswer(true));
                  })
                }
              >
                <AppIcon name="book" size={16} />
                {savedAnswer ? 'Answer saved' : 'Save answer as note'}
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() =>
                  run(() => {
                    void saveLinks(content).then((count) => setSavedLinks(count > 0));
                  })
                }
              >
                <AppIcon name="network" size={16} />
                {savedLinks ? 'Links saved' : 'Save links in this answer'}
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() =>
                  run(() => {
                    const title = answerTitle(content);
                    void saveToVault(
                      {
                        id: `chat-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
                        type: 'markdown',
                        language: 'markdown',
                        title,
                        content,
                      },
                      'Saved from chat',
                    ).then(() => setSavedArtifact(true));
                  })
                }
              >
                <AppIcon name="package" size={16} />
                {savedArtifact ? 'Saved as artifact' : 'Save as artifact'}
              </button>
            </>
          )}

          <div className="msg-actions-menu__sep" role="separator" />
          <button
            type="button"
            role="menuitem"
            className="is-danger"
            onClick={() => void handleDelete()}
          >
            <AppIcon name="trash" size={16} />
            Delete message
          </button>
        </div>
      )}
    </div>
  );
}
