import { memo, useState, useRef, useEffect, useCallback, useMemo } from "react";
import { createPortal } from "react-dom";
import ModelSwitcher from "./ModelSwitcher";
import ModelPicker from "../ModelPicker";
import OfficeExportWatcher, { type OfficeJob } from "./OfficeExportWatcher";
import {
  applyMention as applyAgentMention,
  findMentionToken,
  firstAgentMention,
  type MentionToken,
} from "../../utils/mentions";
import {
  DO_COMMANDS,
  SLASH_COMMANDS,
  commandBadge,
  filterSlashCommands,
  findSlashToken,
  insertSlashCommand,
  leadingCommand,
  parseArtifactCommand,
  removeLeadingCommand,
  stripSlashToken,
  type SlashCommand,
  type SlashToken,
} from "../../utils/slashCommands";
import {
  CREATE_ARTIFACT_OPTIONS,
  buildArtifactPrompt,
} from "../../utils/artifactPrompts";
import { Spinner } from "../../ui/Spinner";
import { AppIcon } from "../../ui/AppIcon";
import LoadingSpinner from "../LoadingSpinner";
import AgentAvatar from "../AgentAvatar";
import { ComposerCaption } from "./ComposerCaption";
import DataModeDialog from "../../features/chat/DataModeDialog";
import { openChatTool } from "../../features/chat/chatTools";
import { botStateFor } from "../../bots/config";
import MicWave from "./MicWave";
import { useApp } from "../../AppContext";
import type { ActivityMode, ResponseStyle } from "../../AppContext";
import { useCommandHandlers } from "../../commands/useCommand";
import { useChatStreamActions } from "../../stream/context";
import { memoryForScope } from "../../utils/chatMemory";
import { summarizeContextBudget } from "../../utils/chatContext";
import { DEFAULT_CONTEXT_WINDOW, useContextWindow } from "../../hooks/useContextWindow";
import { routeChatSubMode } from "../../utils/chatRouting";
import { captureBrowserScreen, dataUrlToFile, readClipboardPayload } from "../../utils/capture";
import { api } from "../../api";
import { useVoiceInput } from "../../hooks/useVoiceInput";
import { useComposerDraft } from "../../hooks/useComposerDraft";
import {
  promptToSlashCommand,
  renderPromptTemplate,
  templateVariables,
  type PromptTemplate,
} from "../../utils/prompts";
import { resolveScope } from "../../lib/scope";
import type { AgentListItem, ModelItem } from "../../types";
import {
  PromptInput,
  PromptInputAction,
  PromptInputActions,
  PromptInputTextarea,
} from "./prompt-kit/prompt-input";
import { Button, Popover } from "../../ui/primitives";

async function fileToBase64(file: File): Promise<string> {
  const buffer = await file.arrayBuffer();
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

const TEXT_ATTACHMENT_RE =
  /\.(txt|md|markdown|csv|tsv|json|jsonl|yaml|yml|toml|ini|xml|html?|py|js|ts|tsx|jsx|sql|log|rst)$/i;

function SlashCommandIcon({ command }: { command: SlashCommand; size?: number }) {
  if (command.artifact === 'word' || command.artifact === 'document') {
    return <AppIcon name="document" size={16} />;
  }
  if (command.artifact === 'pptx') {
    return <AppIcon name="presentation" size={16} />;
  }
  if (command.artifact === 'webpage') {
    return <AppIcon name="globe" size={16} />;
  }
  if (command.artifact === 'code') {
    return <AppIcon name="code" size={16} />;
  }
  if (command.mode === 'moe') {
    return <AppIcon name="users" size={16} />;
  }
  if (command.mode === 'deep_research') {
    return <AppIcon name="search" size={16} />;
  }
  return <AppIcon name="spark" size={16} />;
}

/**
 * Build the hidden model prompt for a composer skill. Docx/pptx skills prefer
 * the detailed instructions shipped by the backend skill registry; the local
 * prompt builder is the offline fallback.
 */
async function buildSkillRequest(command: SlashCommand, query: string): Promise<string> {
  const fallback = command.artifact
    ? buildArtifactPrompt(command.artifact, query)
    : query;
  if (!command.skillId) return fallback;
  try {
    const resolved = await api.agents.skillsAdmin.resolve(
      `${command.command} ${query}`.trim(),
    );
    const instructions = resolved.skill?.instructions?.trim();
    if (resolved.resolved && instructions) {
      return [
        instructions,
        "",
        "USER REQUEST",
        query,
        ...(command.artifact
          ? [
              "",
              "Return the single fenced artifact now. Do not call any tool and do not narrate the instructions.",
            ]
          : []),
      ].join("\n");
    }
  } catch {
    // Offline or an older backend: use the local prompt.
  }
  return fallback;
}

interface InputAreaProps {
  /** Send a plain message through a channel/team/agent instead of the chat stream. */
  onLocalSend?: (text: string, files: File[]) => Promise<void> | void;
  placeholder?: string;
  disabled?: boolean;
  /** A local run is in flight; the send button becomes Stop. */
  busy?: boolean;
  onStop?: () => void;
  /** Agents the @ picker may mention. Defaults to every enabled agent. */
  mentionAgents?: AgentListItem[];
  /** Bind the composer's model picker to a v2 agent instead of a legacy one. */
  agentModel?: {
    value: string;
    provider: string;
    onChange: (model: string, provider: string) => void;
  };
}

const RESPONSE_STYLE_PREFIX: Record<ResponseStyle, string> = {
  default: "",
  brief:
    "Response style: be brief. Lead with the answer in 2-4 sentences, then at most 3 bullets.",
  executive:
    "Response style: executive. Lead with the decision, then the evidence, implications and next step. Keep it under 300 words.",
  technical:
    "Response style: technical. Be precise, include mechanisms, trade-offs, edge cases and concrete examples. Use short sections.",
  teaching:
    "Response style: teaching. Explain from first principles, define terms, use one concrete example and end with a quick check for understanding.",
};

function InputArea({
  onLocalSend,
  placeholder = "Ask me anything...",
  disabled = false,
  busy = false,
  onStop,
  mentionAgents,
  agentModel,
}: InputAreaProps = {}) {
  const {
    chatMode,
    setChatMode,
    llmSubMode,
    setLlmSubMode,
    orchestratorModel,
    setOrchestratorModel,
    workerModel,
    setWorkerModel,
    selectedFiles,
    isGenerating,
    activeSessionId,
    sessions,
    attachedFiles,
    setAttachedFiles,
    currentModel,
    activeView,
    activeProjectId,
    selectedAgentId,
    isRecording,
    setIsRecording,
    isTranscribing,
    setIsTranscribing,
    addToast,
    responseStyle,
    autoRoute,
    chatMemory,
    pinnedContext,
  } = useApp();

  const { send: sendMessage, stop: stopStream } = useChatStreamActions();

  const isChatView = activeView === 'chat' || activeView === 'agents';
  // The Agents view reuses this exact composer but targets the selected
  // agent's own scope (separate sessions + model), not global chat.
  const scope = resolveScope(activeView, {
    agentId: selectedAgentId,
    projectId: activeProjectId,
  });

  const activeMemory = useMemo(
    () =>
      memoryForScope(chatMemory, {
        sessionId: activeSessionId,
        projectId: activeProjectId,
      }),
    [chatMemory, activeSessionId, activeProjectId],
  );
  const showContextStrip =
    activeView === "chat" && (pinnedContext.length > 0 || activeMemory.length > 0);

  const activeSessionMessages = useMemo(
    () => sessions.find((item) => item.id === activeSessionId)?.messages ?? [],
    [sessions, activeSessionId],
  );
  const contextWindow = useContextWindow(currentModel);
  const contextSummary = useMemo(
    () =>
      summarizeContextBudget({
        pinnedContext,
        messages: activeSessionMessages,
        memory: activeMemory.map((item) => item.text),
        budget: contextWindow || DEFAULT_CONTEXT_WINDOW,
      }),
    [pinnedContext, activeSessionMessages, activeMemory, contextWindow],
  );

  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [value, setValue] = useComposerDraft(activeSessionId);
  const [coaching, setCoaching] = useState(false);
  const [selection, setSelection] = useState<{ start: number; end: number } | null>(null);
  const [webSearch, setWebSearch] = useState(() => {
    try {
      return localStorage.getItem("palimind:web-search") !== "0";
    } catch {
      return true;
    }
  });
  const [captureBusy, setCaptureBusy] = useState<"clipboard" | "screenshot" | null>(null);
  const [dataFile, setDataFile] = useState<File | null>(null);
  const [askDepth, setAskDepth] = useState<"fast" | "deep">(() => {
    try {
      return localStorage.getItem("palimind:ask-depth") === "deep" ? "deep" : "fast";
    } catch {
      return "fast";
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem("palimind:ask-depth", askDepth);
    } catch {
      // Storage is optional; the in-memory choice still applies.
    }
  }, [askDepth]);
  useEffect(() => {
    try {
      localStorage.setItem("palimind:web-search", webSearch ? "1" : "0");
    } catch {
      // storage is optional
    }
  }, [webSearch]);
  useEffect(() => {
    if (!value) setSelection(null);
  }, [value]);
  // A quoted message the next send replies to. Set by the message row.
  const [replyTarget, setReplyTarget] = useState<
    { messageId?: number; author: string; content: string } | null
  >(null);
  // When set, the next handleSend() uses this text instead of the composer
  // value. Used by the "regenerate" command to replay a previous message.
  const sendOverrideRef = useRef<string | null>(null);
  // Regenerate turns reuse the prompt already in the transcript and append a
  // sibling answer instead of inserting a duplicate user message.
  const regenerateRef = useRef<{ branchFrom?: number; suppressUserEcho?: boolean } | null>(
    null,
  );
  // Armed fork: the next send starts a new conversation branch at this
  // message. Set by the message row's fork action.
  const [forkTarget, setForkTarget] = useState<{
    sessionId: string;
    messageId: number;
  } | null>(null);
  // Guards the async attachment upload window, before isGenerating flips.
  const sendingRef = useRef(false);

  const [moePopupOpen, setMoePopupOpen] = useState(false);
  const moeBtnRef = useRef<HTMLButtonElement>(null);
  const moePopupRef = useRef<HTMLDivElement>(null);
  const [models, setModels] = useState<ModelItem[]>([]);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [popupPos, setPopupPos] = useState<{ top?: number; bottom?: number; left: number } | null>(null);
  const [allAgents, setAllAgents] = useState<AgentListItem[]>([]);
  // Installed backend skills expose their own slash commands (for example an
  // installed /meeting or /release-notes skill). Built-in composer commands
  // win when a command name overlaps.
  const [extraSkills, setExtraSkills] = useState<SlashCommand[]>([]);
  const [mention, setMention] = useState<MentionToken | null>(null);
  const [mentionIndex, setMentionIndex] = useState(0);
  const [slash, setSlash] = useState<SlashToken | null>(null);
  const [slashIndex, setSlashIndex] = useState(0);
  // Selecting /docx or /pptx arms a skill; the next message is the query.
  const pendingSkillRef = useRef<SlashCommand | null>(null);
  const [pendingSkill, setPendingSkill] = useState<SlashCommand | null>(null);
  // Saved prompts (prompt library): commands from /api/prompts plus the
  // in-progress variable fill-in form.
  const [prompts, setPrompts] = useState<PromptTemplate[]>([]);
  const [promptForm, setPromptForm] = useState<{
    command: SlashCommand;
    fields: string[];
    values: Record<string, string>;
  } | null>(null);
  const [localBusy, setLocalBusy] = useState(false);
  const [officeJob, setOfficeJob] = useState<OfficeJob | null>(null);
  const officeJobId = useRef(0);

  useEffect(() => {
    const load = () =>
      api.agents
        .list()
        .then((d) => setAllAgents((d.agents || []).filter((a) => a.enabled)))
        .catch(() => {});
    void load();
    window.addEventListener('palimind:agents-changed', load);
    return () => window.removeEventListener('palimind:agents-changed', load);
  }, []);

  useEffect(() => {
    api.agents.skillsAdmin
      .commands()
      .then((data) => {
        const builtIn = new Set(SLASH_COMMANDS.map((item) => item.command.toLowerCase()));
        setExtraSkills(
          (data.commands || [])
            .filter((item) => !builtIn.has(item.command.toLowerCase()))
            .map((item) => ({
              id: `skill:${item.skill_id}`,
              command: item.command,
              label: item.name,
              description: item.description,
              keywords: [item.category, 'skill'],
              skillId: item.skill_id,
            })),
        );
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    const loadPrompts = () =>
      api.prompts
        .list()
        .then((data) => setPrompts(data.prompts || []))
        .catch(() => {});
    void loadPrompts();
    window.addEventListener("palimind:prompts-changed", loadPrompts);
    return () => window.removeEventListener("palimind:prompts-changed", loadPrompts);
  }, []);

  // Fork mode is armed from the message row; it only applies to that session.
  useEffect(() => {
    const onForkArmed = (event: Event) => {
      const detail = (event as CustomEvent<{ sessionId?: string; messageId?: number }>).detail;
      if (!detail?.sessionId || !detail.messageId) return;
      setForkTarget({ sessionId: detail.sessionId, messageId: detail.messageId });
      requestAnimationFrame(() => textareaRef.current?.focus());
    };
    window.addEventListener("palimind:fork-armed", onForkArmed);
    return () => window.removeEventListener("palimind:fork-armed", onForkArmed);
  }, []);

  // Leaving the session drops any armed fork (the server marker expires on
  // its own and was only ever armed at send time).
  useEffect(() => {
    if (forkTarget && forkTarget.sessionId !== activeSessionId) setForkTarget(null);
  }, [activeSessionId, forkTarget]);

  const onTranscript = useCallback((text: string) => {
    setValue((prev) => (prev.trim() ? `${prev.trim()} ${text}` : text));
    requestAnimationFrame(() => textareaRef.current?.focus());
  }, [setValue]);
  const onVoiceError = useCallback(
    (message: string) => addToast(message),
    [addToast],
  );
  const { levelRef, startRecording, stopRecording } = useVoiceInput({
    isRecording,
    isTranscribing,
    setIsRecording,
    setIsTranscribing,
    onTranscript,
    onError: onVoiceError,
  });

  const mentionPool = mentionAgents ?? allAgents;
  const mentionMatches = mention
    ? mentionPool.filter((a) =>
        a.name.toLowerCase().includes(mention.query.toLowerCase()) ||
        (a.display_name || "").toLowerCase().includes(mention.query.toLowerCase()),
      )
    : [];

  const applyMention = useCallback(
    (agentName: string) => {
      if (!mention) return;
      const result = applyAgentMention(value, mention, agentName);
      setValue(result.text);
      setMention(null);
      requestAnimationFrame(() => {
        const textarea = textareaRef.current;
        if (!textarea) return;
        textarea.focus();
        textarea.setSelectionRange(result.cursor, result.cursor);
      });
    },
    [mention, value, setValue],
  );

  const updateMention = useCallback((text: string, cursor = text.length) => {
    const token = findMentionToken(text, cursor);
    setMention(token);
    if (token) setMentionIndex(0);
  }, []);

  const promptCommands = useMemo(
    () => prompts.map((prompt) => promptToSlashCommand(prompt)),
    [prompts],
  );
  const slashCommands = useMemo(
    () => [
      ...SLASH_COMMANDS,
      ...(!isChatView && chatMode === "do" ? DO_COMMANDS : []),
      ...extraSkills,
      ...promptCommands,
    ],
    [extraSkills, promptCommands, isChatView, chatMode],
  );
  const slashMatches = slash ? filterSlashCommands(slash.query, slashCommands) : [];
  const activeCommand = useMemo(
    () => leadingCommand(value, slashCommands),
    [value, slashCommands],
  );
  const commandQuery = activeCommand
    ? value.replace(/^\s*[/\\][\w-]+\s*/, '').trim()
    : '';

  const updateSlash = useCallback((text: string, cursor = text.length) => {
    // Don't open the slash menu inside an @agent mention.
    if (findMentionToken(text, cursor)) {
      setSlash(null);
      return;
    }
    const token = findSlashToken(text, cursor);
    setSlash(token);
    if (token) setSlashIndex(0);
  }, []);

  /** Turn a leading `/prompt [args]` into its expanded template text. */
  const expandPromptCommand = useCallback(
    (command: SlashCommand, text: string) => {
      const template = command.template || "";
      if (!template) return;
      const args = text.replace(/^\s*[/\\][\w-]+\s*/, "").trim();
      const values: Record<string, string> = {};
      let trailing = "";
      if (args) {
        if (templateVariables(template).includes("input")) values.input = args;
        else trailing = args;
      }
      const rendered = renderPromptTemplate(template, values);
      const missing = templateVariables(rendered);
      const finalText = trailing ? `${rendered}\n\n${trailing}` : rendered;
      setSlash(null);
      setValue(finalText);
      if (missing.length) {
        setPromptForm({ command, fields: missing, values });
      }
      requestAnimationFrame(() => textareaRef.current?.focus());
    },
    // setValue/textareaRef are stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  const applySlash = useCallback(
    (command: SlashCommand) => {
      if (!slash) return;
      if (command.promptId && command.template) {
        // A saved prompt: the template (with its {variables}) becomes the
        // composer text; variables without values open the fill-in form.
        const cleaned = stripSlashToken(value, slash);
        const template = command.template;
        const missing = templateVariables(template);
        pendingSkillRef.current = null;
        setPendingSkill(null);
        setSlash(null);
        if (!missing.length) {
          setValue(cleaned ? `${cleaned}\n\n${template}` : template);
        } else {
          setValue(cleaned);
          setPromptForm({ command, fields: missing, values: {} });
        }
        requestAnimationFrame(() => textareaRef.current?.focus());
        return;
      }
      if (command.artifact || command.skillId || command.id.startsWith("do-")) {
        // Keep the command in the composer so the user can see and edit what
        // will run. The transcript keeps the same text; the detailed skill
        // prompt is still assembled only at send time. Do commands are parsed
        // by the backend, so they stay literal.
        const result = insertSlashCommand(value, slash, command);
        pendingSkillRef.current = null;
        setPendingSkill(null);
        setSlash(null);
        setValue(result.text);
        requestAnimationFrame(() => {
          const textarea = textareaRef.current;
          if (!textarea) return;
          textarea.focus();
          textarea.setSelectionRange(result.cursor, result.cursor);
        });
        return;
      }
      // Mode commands switch the runtime immediately; they are not sent as
      // text to the model, so the token is removed from the query.
      const cleaned = stripSlashToken(value, slash);
      pendingSkillRef.current = null;
      setPendingSkill(null);
      setValue(cleaned);
      if (command.mode) {
        void handleSubModeChange(command.mode);
      }
      requestAnimationFrame(() => textareaRef.current?.focus());
    },
    // handleSendRef/handleSubModeChange are declared below but stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [slash, value],
  );
  const isEmpty = !value.trim() && attachedFiles.length === 0;

  /** Fill-in form confirmed: splice the completed prompt into the composer. */
  const confirmPromptForm = useCallback(() => {
    if (!promptForm) return;
    const rendered = renderPromptTemplate(promptForm.command.template || "", promptForm.values);
    setValue((prev) => (prev.trim() ? `${prev.trim()}\n\n${rendered}` : rendered));
    setPromptForm(null);
    requestAnimationFrame(() => textareaRef.current?.focus());
  }, [promptForm, setValue]);
  const showStop = busy || (!onLocalSend && isGenerating);
  const sendDisabled = disabled || (onLocalSend ? localBusy : false) || isEmpty;
  const composerPlaceholder = pendingSkill
    ? "Describe what you need..."
    : forkTarget
      ? "Describe the new direction for this branch..."
      : activeCommand && !commandQuery
      ? `Describe the ${activeCommand.label.toLowerCase()} you need...`
      : !isChatView && chatMode === "do"
        ? "Tell this space what to make — notes, a document, a deck…"
        : !isChatView
          ? "Ask this space — answers cite their sources…"
          : placeholder;

  const adjustHeight = useCallback(() => {
    const ta = textareaRef.current;
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = `${ta.scrollHeight}px`;
  }, []);

  useEffect(() => {
    adjustHeight();
  }, [value, adjustHeight]);

  const updatePopupPos = useCallback(() => {
    if (!moeBtnRef.current) return;
    const rect = moeBtnRef.current.getBoundingClientRect();
    const popupWidth = 340;
    const popupHeight = 400;

    let left = rect.right - popupWidth;
    if (left < 16) left = 16;
    if (left + popupWidth > window.innerWidth - 16) {
      left = window.innerWidth - popupWidth - 16;
    }

    const spaceAbove = rect.top;
    if (spaceAbove >= popupHeight || spaceAbove > window.innerHeight - rect.bottom) {
      setPopupPos({
        bottom: window.innerHeight - rect.top + 8,
        left,
      });
    } else {
      setPopupPos({
        top: rect.bottom + 8,
        left,
      });
    }
  }, []);

  useEffect(() => {
    if (!moePopupOpen) return;
    updatePopupPos();
    window.addEventListener("resize", updatePopupPos);
    window.addEventListener("scroll", updatePopupPos, true);
    return () => {
      window.removeEventListener("resize", updatePopupPos);
      window.removeEventListener("scroll", updatePopupPos, true);
    };
  }, [moePopupOpen, updatePopupPos, llmSubMode]);

  useEffect(() => {
    if (!moePopupOpen) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (
        moePopupRef.current &&
        !moePopupRef.current.contains(e.target as Node) &&
        moeBtnRef.current &&
        !moeBtnRef.current.contains(e.target as Node)
      ) {
        setMoePopupOpen(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, [moePopupOpen]);

  const fetchModels = useCallback(async () => {
    setModelsLoading(true);
    try {
      const data = await api.models.list();
      if (data.models) setModels(data.models);
    } catch {
      // silently fail
    }
    setModelsLoading(false);
  }, []);

  useEffect(() => {
    if (moePopupOpen && models.length === 0) {
      fetchModels();
    }
  }, [moePopupOpen, models.length, fetchModels]);

  const handleSubModeChange = useCallback(
    async (mode: "default" | "moe" | "deep_research") => {
      setLlmSubMode(mode);
      try {
        await api.config.setMoe({ moe_sub_mode: mode }, scope);
      } catch (e) {
        console.error("Failed to save sub mode:", e);
      }
    },
    [setLlmSubMode, scope],
  );

  const parseParamsB = (model: ModelItem): number => {
    if (model.parameter_size) {
      const m = model.parameter_size.match(/^(\d+(?:\.\d+)?)/);
      if (m) return parseFloat(m[1]);
    }
    const mId = model.model_id.toLowerCase();
    const parts = mId.split(":");
    if (parts.length > 1) {
      const sizeM = parts[1].match(/^(\d+(?:\.\d+)?)/);
      if (sizeM) return parseFloat(sizeM[1]);
    }
    const nameM = mId.match(/(\d+)b/);
    if (nameM) return parseFloat(nameM[1]);
    return 7;
  };

  const sortedModels = [...models].sort(
    (a, b) => parseParamsB(b) - parseParamsB(a),
  );

  // Online (OpenCode proxy) models have no local size metadata.
  const isOnline = (m: ModelItem) => !m.parameter_size && !m.size_gb;

  const attachFile = useCallback((file: File) => {
    setAttachedFiles([...attachedFiles, file]);
  }, [attachedFiles, setAttachedFiles]);

  const captureClipboard = useCallback(async () => {
    setCaptureBusy("clipboard");
    try {
      const payload = await readClipboardPayload();
      if (payload.file) attachFile(payload.file);
      if (payload.text) {
        setValue((current) => (current.trim() ? `${current.trim()}\n${payload.text}` : payload.text || ""));
      }
      if (!payload.file && !payload.text) {
        addToast("Nothing readable in the clipboard. Copy text or an image first.", { tone: "info" });
      } else if (payload.file) {
        addToast("Clipboard image attached", { tone: "success" });
      } else {
        addToast("Clipboard text added to the composer", { tone: "success" });
      }
    } catch {
      addToast("Could not read the clipboard.", { tone: "error" });
    } finally {
      setCaptureBusy(null);
    }
  }, [attachFile, addToast, setValue]);

  const captureScreenshot = useCallback(async () => {
    setCaptureBusy("screenshot");
    try {
      let file: File | null = null;
      try {
        const result = await api.desktop.screenshot({ screen: 0, annotate: false });
        if (result.ok && result.data?.image) {
          file = dataUrlToFile(result.data.image, `screenshot-${Date.now()}.png`);
        }
      } catch {
        // Browser fallback below.
      }
      if (!file) file = await captureBrowserScreen();
      if (!file) {
        addToast("Could not capture the screen. The desktop app or screen permission is required.", {
          tone: "error",
        });
        return;
      }
      attachFile(file);
      addToast("Screenshot attached", { tone: "success" });
    } finally {
      setCaptureBusy(null);
    }
  }, [attachFile, addToast]);

  const applyCoachedPrompt = useCallback(
    async (target: "all" | "selection" = "all") => {
      const range = target === "selection" ? selection : null;
      const text = range ? value.slice(range.start, range.end) : value;
      if (!text.trim()) {
        addToast(range ? "Select some text first." : "Type a prompt first.", { tone: "info" });
        return;
      }
      setCoaching(true);
      try {
        const data = await api.chat.coach(text);
        const prompt = data.prompt?.trim();
        if (!prompt) return;
        if (range) {
          const next = `${value.slice(0, range.start)}${prompt}${value.slice(range.end)}`;
          setValue(next);
          setSelection(null);
          requestAnimationFrame(() => {
            const textarea = textareaRef.current;
            if (!textarea) return;
            textarea.focus();
            const cursor = range.start + prompt.length;
            textarea.setSelectionRange(cursor, cursor);
          });
        } else {
          setValue(prompt);
          requestAnimationFrame(() => textareaRef.current?.focus());
        }
      } catch (e) {
        addToast(e instanceof Error ? e.message : "Could not improve the prompt.", { tone: "error" });
      } finally {
        setCoaching(false);
      }
    },
    [value, selection, addToast, setValue],
  );

  const updateSelection = useCallback((textarea: HTMLTextAreaElement) => {
    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    setSelection(end > start ? { start, end } : null);
  }, []);

  const attachFiles = useCallback(
    (files: FileList | File[]) => {
      const list = Array.from(files);
      if (list.length === 0) return;
      setAttachedFiles([...attachedFiles, ...list]);
    },
    [attachedFiles, setAttachedFiles],
  );

  const openFilePicker = useCallback(() => {
    fileInputRef.current?.click();
  }, []);

  const handleSend = useCallback(async () => {
    if (onLocalSend) {
      const text = value.trim();
      if (!text || localBusy || disabled) return;
      const files = attachedFiles.slice();
      setLocalBusy(true);
      setValue("");
      setMention(null);
      setSlash(null);
      setAttachedFiles([]);
      try {
        await onLocalSend(text, files);
      } catch (e) {
        addToast(e instanceof Error ? e.message : "Could not send message", { tone: "error" });
      } finally {
        setLocalBusy(false);
      }
      return;
    }
    if (activeView === "agents" && selectedAgentId && isGenerating && !sendingRef.current) {
      const text = value.trim();
      if (!text) return;
      sendingRef.current = true;
      setLocalBusy(true);
      try {
        const result = await api.agents.send(selectedAgentId, text, {
          threadId: activeSessionId || undefined,
          clientMessageId: `chat-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
          expectsReply: true,
        });
        if (result.error) {
          addToast(result.error, { tone: "error" });
          return;
        }
        setValue("");
        setReplyTarget(null);
        addToast("Queued — the agent will pick this up next.", { tone: "success" });
        window.dispatchEvent(new CustomEvent("palimind:agents-changed"));
      } catch (e) {
        addToast(e instanceof Error ? e.message : "Could not queue the message", { tone: "error" });
      } finally {
        setLocalBusy(false);
        sendingRef.current = false;
      }
      return;
    }
    if (isGenerating || sendingRef.current || disabled) {
      sendOverrideRef.current = null;
      regenerateRef.current = null;
      if (isGenerating && isChatView) {
        addToast("Stop the current response to send another.", { tone: "info" });
      }
      return;
    }
    const override = sendOverrideRef.current;
    sendOverrideRef.current = null;
    const regenerate = regenerateRef.current;
    regenerateRef.current = null;
    // A replayed message (regenerate / edit-and-resend) must not consume the
    // user's in-progress draft or attachments.
    const fromComposer = override === null;
    const files = fromComposer ? attachedFiles : [];
    const text = (override ?? value).trim();
    if (!text && files.length === 0) return;

    // Do mode owns its deliverable commands (/pptx, /docx, /notes …). The
    // composer's artifact skills would otherwise rewrite the command into a
    // hidden prompt before the backend can read it.
    const isDoMode = !isChatView && chatMode === "do";

    const exactSkill = fromComposer && !isDoMode
      ? slashCommands.find(
          (item) =>
            (item.artifact || item.skillId) &&
            item.command.toLowerCase() === text.replace(/^\\/, '/').toLowerCase(),
        )
      : null;
    if (exactSkill) {
      // The command stays in the composer: the user still needs to say what
      // the document or deck should be about.
      setSlash(null);
      addToast(`Add a topic after ${exactSkill.command}.`);
      requestAnimationFrame(() => textareaRef.current?.focus());
      return;
    }

    // A leading saved prompt (`/weekly-plan`) is expanded into its template
    // text instead of being sent literally; unfilled variables open the form.
    if (fromComposer) {
      const leadingPrompt = leadingCommand(text, slashCommands);
      if (leadingPrompt?.promptId && leadingPrompt.template) {
        expandPromptCommand(leadingPrompt, text);
        return;
      }
    }

    // A skill selected in the composer is visible in the transcript, but the
    // model receives the detailed skill prompt instead of the raw command.
    const pending = fromComposer && !isDoMode ? pendingSkillRef.current : null;
    pendingSkillRef.current = null;
    setPendingSkill(null);
    const direct = isDoMode ? null : parseArtifactCommand(text, slashCommands);
    const activeSkill = pending ?? direct?.command ?? null;
    const skillQuery = pending ? text : (direct?.query ?? "");
    if (activeSkill?.skillId || activeSkill?.artifact) {
      void api.agents.skillsAdmin
        .recordRun({
          skillId: activeSkill.skillId || activeSkill.command,
          command: activeSkill.command,
          query: skillQuery,
        })
        .catch(() => undefined);
    }
    let visibleText = text;
    let modelText = text;

    // A forked branch: arm it server-side so this turn is re-parented at the
    // fork point instead of continuing the previous path.
    if (fromComposer && forkTarget && forkTarget.sessionId === activeSessionId) {
      try {
        const forkData = await api.sessions.forkMessage(
          activeSessionId,
          forkTarget.messageId,
          scope,
        );
        if (forkData.error) {
          addToast(forkData.error);
          return;
        }
      } catch {
        addToast("Could not start the branch.");
        return;
      }
      setForkTarget(null);
    }

    sendingRef.current = true;
    try {
      if (activeSkill) {
        if (!skillQuery) {
          addToast("Add a topic after the skill command.");
          return;
        }
        const option = CREATE_ARTIFACT_OPTIONS.find(
          (item) => item.kind === activeSkill.artifact,
        );
        if (option?.officeFormat) {
          officeJobId.current += 1;
          setOfficeJob({
            format: option.officeFormat,
            title: option.label,
            id: officeJobId.current,
          });
        }
        modelText = await buildSkillRequest(activeSkill, skillQuery);
        visibleText = pending
          ? `${activeSkill.command} ${skillQuery}`.trim()
          : text;
      }
      // Upload attachments for multimodal chat (images/PDFs/text). Separately,
      // index text-like files as captures so document-mode RAG can find them.
      const attachmentIds: string[] = [];
      if (files.length > 0) {
        const uploaded = await Promise.all(
          files.map(async (file) => {
            try {
              const data = await fileToBase64(file);
              const res = await api.uploads.create(
                file.name,
                file.type || "application/octet-stream",
                data,
              );
              if (res.error) {
                addToast(`${file.name}: ${res.error}`);
                return null;
              }
              return res.upload?.id ?? null;
            } catch (e) {
              addToast(
                `${file.name}: ${e instanceof Error ? e.message : String(e)}`,
              );
              return null;
            }
          }),
        );
        attachmentIds.push(...uploaded.filter((id): id is string => Boolean(id)));

        const textFiles = files.filter(
          (file) => file.type.startsWith("text/") || TEXT_ATTACHMENT_RE.test(file.name),
        );
        if (textFiles.length > 0) {
          try {
            await Promise.all(
              textFiles.map(async (file) => {
                const content = await file.text();
                await fetch("/api/capture/file", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ name: file.name, content }),
                });
              }),
            );
          } catch (e) {
            console.error("attachment capture upload failed:", e);
          }
        }
      }

      if (fromComposer) {
        setValue("");
        setAttachedFiles([]);
        setReplyTarget(null);
      }

      // ── activity-chain metadata (same shell for every mode) ───────────
      const agentInfo = selectedAgentId
        ? allAgents.find((a) => a.id === selectedAgentId)
        : undefined;
      const routedSubMode =
        isChatView && activeView === "chat" && !activeSkill
          ? routeChatSubMode(text, llmSubMode, autoRoute)
          : llmSubMode;
      let actMode: ActivityMode = "llm";
      let actTitle = "LLM";
      if (activeView === "agents") {
        actMode = "agent";
        actTitle = agentInfo?.display_name || agentInfo?.name || "Agent";
      } else if (chatMode === "ask") {
        actMode = "document";
        actTitle = "Ask";
      } else if (chatMode === "do") {
        actMode = "document";
        actTitle = "Do";
      } else if (activeSkill) {
        actMode = "llm";
        actTitle = "LLM";
      } else if (routedSubMode === "moe") {
        actMode = "moe";
        actTitle = "Mixture of Experts";
      } else if (routedSubMode === "deep_research") {
        actMode = "deep_research";
        actTitle = "Deep Research";
      }

      // A mention anywhere in the message routes the turn to that agent, even
      // in the Agents view. The activity avatar must follow the responder.
      const mentionedName = firstAgentMention(visibleText);
      const mentionedAgent = mentionedName
        ? allAgents.find((a) => a.name === mentionedName)
        : undefined;
      const agentLoading = mentionedAgent
        ? {
            seed: mentionedAgent.id,
            name: mentionedAgent.name,
          }
        : null;

      // The avatar shown while the agent answers: the @mentioned agent wins,
      // otherwise the selected agent in the Agents view.
      const activityAgent =
        mentionedAgent || (actMode === "agent" && agentInfo ? agentInfo : undefined);
      if (mentionedAgent && actMode === "agent") {
        actTitle = mentionedAgent.display_name || mentionedAgent.name;
      }

      const mode = isChatView ? "llm" : chatMode;
      const stylePrefix =
        isChatView && activeView === "chat" && !activeSkill
          ? RESPONSE_STYLE_PREFIX[responseStyle]
          : "";
      if (stylePrefix) modelText = `${stylePrefix}\n\n${modelText}`;
      const relevantMemory = memoryForScope(chatMemory, {
        sessionId: activeSessionId,
        projectId: activeProjectId,
      });
      if (isChatView && activeView === "chat" && !activeSkill && relevantMemory.length > 0) {
        modelText = `Known facts about the user (use only when relevant, never repeat them back verbatim):\n- ${relevantMemory.map((item) => item.text).join("\n- ")}\n\n${modelText}`;
      }
      if (isChatView && activeView === "chat" && !activeSkill && pinnedContext.length > 0) {
        const context = pinnedContext
          .map((item) => `## ${item.kind === "artifact" ? "Artifact" : "Pinned context"}: ${item.title}\n${item.content.slice(0, 4000)}`)
          .join("\n\n");
        modelText = `Use this context when it is relevant to the request:\n\n${context}\n\n---\n\n${modelText}`;
      }

      sendMessage({
        text: modelText,
        userText: visibleText || "Sent attachments.",
        mode,
        scope,
        sessionId: activeSessionId,
        subMode: mode === "llm" ? (activeSkill ? "default" : routedSubMode) : undefined,
        // Web search is controlled from the composer tools menu.
        webSearch,
        // Ask uses the FlashAsk fast path by default; Deep runs the original
        // agentic multi-hop loop.
        ragMode: chatMode === "ask" ? (askDepth === "deep" ? "always" : "fast") : undefined,
        displayText: activeSkill ? visibleText : undefined,
        files: selectedFiles.size > 0 ? Array.from(selectedFiles) : undefined,
        attachmentIds: attachmentIds.length > 0 ? attachmentIds : undefined,
        replyTo: fromComposer && isChatView ? replyTarget?.messageId : undefined,
        regenerateFrom: regenerate?.branchFrom,
        suppressUserEcho: regenerate?.suppressUserEcho,
        activity: {
          mode: actMode,
          title: actTitle,
          subtitle: actMode === "agent" ? "agent" : undefined,
          seed: activityAgent ? activityAgent.id : undefined,
          agentAvatar: activityAgent
            ? {
                config: activityAgent.avatar_config,
                type: activityAgent.avatar_type,
                upload: activityAgent.avatar_upload,
              }
            : undefined,
        },
        agentLoading,
      });
    } finally {
      sendingRef.current = false;
    }
  }, [
    value,
    isGenerating,
    chatMode,
    askDepth,
    isChatView,
    scope,
    llmSubMode,
    activeSessionId,
    activeProjectId,
    selectedFiles,
    attachedFiles,
    setAttachedFiles,
    allAgents,
    activeView,
    selectedAgentId,
    onLocalSend,
    localBusy,
    disabled,
    slashCommands,
    expandPromptCommand,
    sendMessage,
    addToast,
    replyTarget?.messageId,
    forkTarget,
    responseStyle,
    autoRoute,
    chatMemory,
    pinnedContext,
    webSearch,
    setValue,
  ]);

  const findLastMessage = useCallback(
    (role: "user" | "system") => {
      const sess =
        sessions.find((s) => s.id === activeSessionId) ??
        (sessions.length > 0 ? sessions[sessions.length - 1] : undefined);
      if (!sess?.messages) return undefined;
      for (let i = sess.messages.length - 1; i >= 0; i--) {
        if (sess.messages[i].role === role) return sess.messages[i];
      }
      return undefined;
    },
    [sessions, activeSessionId],
  );

  useCommandHandlers({
    "chat.stop": () => {
      if (!isGenerating) {
        addToast("Nothing is generating.");
        return;
      }
      stopStream();
    },
    "chat.copy-last": () => {
      const last = findLastMessage("system");
      if (!last?.content) {
        addToast("No response to copy yet.");
        return;
      }
      navigator.clipboard
        .writeText(last.content)
        .then(() => addToast("Copied response to clipboard"))
        .catch(() => addToast("Could not access the clipboard"));
    },
    "chat.regenerate": () => {
      if (isGenerating) {
        addToast("A response is already generating.");
        return;
      }
      const last = findLastMessage("user");
      if (!last?.content) {
        addToast("No message to regenerate.");
        return;
      }
      sendOverrideRef.current = last.content;
      void handleSend();
    },
    "chat.attach": () => {
      textareaRef.current?.focus();
      addToast("Drop files onto the composer to attach them.");
    },
  });

  // Allow ChatArea's message actions to regenerate / edit-and-resend a
  // specific message by replaying its text through the normal send path.
  const handleSendRef = useRef(handleSend);
  handleSendRef.current = handleSend;

  useEffect(() => {
    const handler = (e: Event) => {
      const detail = (e as CustomEvent).detail as
        | { content?: string; branchFrom?: number; suppressUserEcho?: boolean }
        | undefined;
      const content = detail?.content;
      if (typeof content !== 'string' || !content.trim()) return;
      sendOverrideRef.current = content;
      regenerateRef.current =
        detail?.branchFrom != null
          ? {
              branchFrom: detail.branchFrom,
              suppressUserEcho: Boolean(detail.suppressUserEcho),
            }
          : null;
      void handleSendRef.current();
    };
    window.addEventListener('palimind:regenerate-message', handler);
    return () => window.removeEventListener('palimind:regenerate-message', handler);
  }, []);

  // Surfaces can pre-fill the composer (e.g. "continue" actions).
  useEffect(() => {
    const handler = (e: Event) => {
      const text = (e as CustomEvent).detail?.text as string | undefined;
      if (typeof text !== 'string') return;
      setValue(text);
      requestAnimationFrame(() => textareaRef.current?.focus());
    };
    const agentHandler = (e: Event) => {
      const detail = (e as CustomEvent).detail as
        | { messageId?: number; author?: string; content?: string }
        | undefined;
      if (!detail?.content) return;
      setReplyTarget({
        messageId: detail.messageId,
        author: detail.author || 'message',
        content: detail.content,
      });
      requestAnimationFrame(() => textareaRef.current?.focus());
    };
    window.addEventListener('palimind:prefill-composer', handler);
    window.addEventListener('palimind:agent-prefill', handler);
    window.addEventListener('palimind:agent-reply', agentHandler);
    return () => {
      window.removeEventListener('palimind:prefill-composer', handler);
      window.removeEventListener('palimind:agent-prefill', handler);
      window.removeEventListener('palimind:agent-reply', agentHandler);
    };
  }, [setValue]);

  useEffect(() => {
    setReplyTarget(null);
  }, [activeSessionId]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    // Enter while an IME is composing confirms the candidate; never submit.
    if (e.nativeEvent.isComposing || e.keyCode === 229) return;
    if (e.key === "Escape" && pendingSkillRef.current) {
      e.preventDefault();
      pendingSkillRef.current = null;
      setPendingSkill(null);
      setValue("");
      return;
    }
    if (e.key === "Escape" && promptForm) {
      e.preventDefault();
      setPromptForm(null);
      return;
    }
    if (e.key === "Escape" && selection) {
      e.preventDefault();
      setSelection(null);
      return;
    }
    if (slash && slashMatches.length > 0) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setSlashIndex((i) => (i + 1) % slashMatches.length);
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setSlashIndex((i) => (i - 1 + slashMatches.length) % slashMatches.length);
        return;
      }
      if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault();
        applySlash(slashMatches[slashIndex]);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        setSlash(null);
        return;
      }
    }
    if (mention && mentionMatches.length > 0) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setMentionIndex((i) => (i + 1) % mentionMatches.length);
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setMentionIndex((i) => (i - 1 + mentionMatches.length) % mentionMatches.length);
        return;
      }
      if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault();
        applyMention(mentionMatches[mentionIndex].name);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        setMention(null);
        return;
      }
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const removeAttachment = (index: number) => {
    setAttachedFiles(attachedFiles.filter((_, i) => i !== index));
  };

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    e.currentTarget.classList.add("drag-over");
  };
  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    e.currentTarget.classList.remove("drag-over");
  };
  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    e.currentTarget.classList.remove("drag-over");
    if (e.dataTransfer.files.length) {
      setAttachedFiles([...attachedFiles, ...Array.from(e.dataTransfer.files)]);
    }
  };

  const isAdvancedMode = chatMode === "llm" && llmSubMode !== "default";
  const selectedAgent =
    activeView === "agents" && selectedAgentId
      ? allAgents.find((agent) => agent.id === selectedAgentId)
      : undefined;
  const modeLabel =
    llmSubMode === "moe"
      ? "Mixture of Experts"
      : llmSubMode === "deep_research"
        ? "Deep Research"
        : "Default";

  return (
    <div className="input-area">
      {!isChatView && (
        <div className="chat-mode-toggle">
          <div className="mode-switch" role="tablist" aria-label="Knowledge mode">
            <button
              type="button"
              role="tab"
              aria-selected={chatMode !== "do"}
              className={`mode-switch__btn${chatMode !== "do" ? " is-active" : ""}`}
              title="Ask: answers only, cited from this space"
              onClick={() => setChatMode("ask")}
            >
              Ask
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={chatMode === "do"}
              className={`mode-switch__btn${chatMode === "do" ? " is-active" : ""}`}
              title="Do: build notes, documents or decks from this space"
              onClick={() => setChatMode("do")}
            >
              Do
            </button>
          </div>
          {chatMode === "ask" && (
            <div className="depth-switch" role="group" aria-label="Ask depth">
              <button
                type="button"
                className={askDepth === "fast" ? "is-active" : ""}
                title="Fast: single-pass retrieval and instant factual answers"
                onClick={() => setAskDepth("fast")}
              >
                Fast
              </button>
              <button
                type="button"
                className={askDepth === "deep" ? "is-active" : ""}
                title="Deep: agentic multi-hop retrieval"
                onClick={() => setAskDepth("deep")}
              >
                Deep
              </button>
            </div>
          )}
        </div>
      )}



      {replyTarget && (
        <div className="composer-reply-chip" role="status">
          <span className="composer-reply-chip__label">Replying to {replyTarget.author}</span>
          <span className="composer-reply-chip__text">
            {replyTarget.content.replace(/\s+/g, " ").slice(0, 120)}
          </span>
          <button
            type="button"
            aria-label="Cancel reply"
            onClick={() => setReplyTarget(null)}
          >
            ×
          </button>
        </div>
      )}

      {promptForm && (
        <div className="prompt-form" role="form" aria-label={`Fill in ${promptForm.command.label}`}>
          <div className="prompt-form__head">
            <span className="prompt-form__icon">
              <AppIcon name="spark" size={16} />
            </span>
            <code className="prompt-form__command">{promptForm.command.command}</code>
            <span className="prompt-form__label">{promptForm.command.label}</span>
            <button
              type="button"
              className="prompt-form__close"
              aria-label="Close prompt form"
              onClick={() => setPromptForm(null)}
            >
              ×
            </button>
          </div>
          {promptForm.fields.map((field, index) => (
            <label key={field} className="prompt-form__field">
              <span className="prompt-form__field-name">{`{${field}}`}</span>
              <input
                autoFocus={index === 0}
                value={promptForm.values[field] ?? ""}
                placeholder={`Value for ${field}`}
                onChange={(event) =>
                  setPromptForm((form) =>
                    form ? { ...form, values: { ...form.values, [field]: event.target.value } } : form,
                  )
                }
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    confirmPromptForm();
                  }
                }}
              />
            </label>
          ))}
          <div className="prompt-form__actions">
            <Button size="sm" variant="secondary" onClick={() => setPromptForm(null)}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" onClick={confirmPromptForm}>
              Insert prompt
            </Button>
          </div>
        </div>
      )}

      {forkTarget && (
        <div className="composer-reply-chip composer-fork-chip" role="status">
          <span className="composer-reply-chip__label">Forking from message #{forkTarget.messageId}</span>
          <span className="composer-reply-chip__text">
            Your next message starts a new branch — the current path stays switchable.
          </span>
          <button
            type="button"
            aria-label="Cancel fork"
            onClick={() => setForkTarget(null)}
          >
            ×
          </button>
        </div>
      )}

      <input
        ref={fileInputRef}
        type="file"
        multiple
        hidden
        onChange={(event) => {
          if (event.target.files) attachFiles(event.target.files);
          event.target.value = "";
        }}
      />

      {(showContextStrip || contextSummary.totalTokens > 0) && (
        <div className="composer-context-strip" aria-label="Chat context">
          <span className="composer-context-strip__label">Context</span>
          {pinnedContext.length > 0 && (
            <button
              type="button"
              className="composer-context-strip__chip"
              onClick={() => openChatTool("context")}
            >
              {pinnedContext.length} pinned
            </button>
          )}
          {activeMemory.length > 0 && (
            <button
              type="button"
              className="composer-context-strip__chip"
              onClick={() => openChatTool("memory")}
            >
              {activeMemory.length} remembered
            </button>
          )}
          <button
            type="button"
            className={`composer-context-strip__chip composer-context-strip__meter${
              contextSummary.pct >= 80 ? " is-high" : ""
            }`}
            onClick={() => openChatTool("context")}
            title={`${contextSummary.totalTokens.toLocaleString()} of ${(
              contextWindow || DEFAULT_CONTEXT_WINDOW
            ).toLocaleString()} tokens estimated`}
          >
            {contextSummary.pct}% context
          </button>
          <button
            type="button"
            className="composer-context-strip__manage"
            onClick={() => openChatTool("context")}
          >
            Manage
          </button>
        </div>
      )}

      <PromptInput
        className="ai-command-center"
        id="ai-command-center"
        value={value}
        onValueChange={(nextValue) => {
          setValue(nextValue);
          updateMention(nextValue);
          updateSlash(nextValue);
        }}
        isLoading={showStop}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
      >
        {selection && (
          <button
            type="button"
            className="composer-improve-chip"
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => void applyCoachedPrompt("selection")}
            disabled={coaching}
            title="Improve the selected text with the local model"
          >
            {coaching ? (
              <Spinner size={16} decorative />
            ) : (
              <AppIcon name="spark" size={16} />
            )}
            Improve selection
          </button>
        )}
        {attachedFiles.length > 0 && (
          <div className="attachment-chips">
            {attachedFiles.map((file, idx) => (
              <div key={idx} className="attachment-chip">
                <span className="chip-icon">
                  <svg
                    width="14"
                    height="14"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                  >
                    <path d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z" />
                    <polyline points="13 2 13 9 20 9" />
                  </svg>
                </span>
                <span className="chip-name" title={file.name}>
                  {file.name}
                </span>
                <span className="chip-size">
                  {(file.size / 1024).toFixed(1)}KB
                </span>
                {/\.(csv|xlsx?|json)$/i.test(file.name) && (
                  <button
                    type="button"
                    className="chip-action"
                    title="Profile this data"
                    onClick={() => setDataFile(file)}
                  >
                    <AppIcon name="chart" size={16} />
                    Profile
                  </button>
                )}
                <button
                  type="button"
                  className="chip-remove"
                  aria-label={`Remove ${file.name}`}
                  title={`Remove ${file.name}`}
                  onClick={() => removeAttachment(idx)}
                >
                  <svg
                    width="12"
                    height="12"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                  >
                    <line x1="18" y1="6" x2="6" y2="18" />
                    <line x1="6" y1="6" x2="18" y2="18" />
                  </svg>
                </button>
              </div>
            ))}
          </div>
        )}

        {activeCommand && (activeCommand.artifact || activeCommand.skillId) && (
          <div
            className="composer-command-chip"
            role="status"
            title={`${activeCommand.command} · ${activeCommand.description}`}
          >
            <span className="composer-command-chip__icon">
              <SlashCommandIcon command={activeCommand} size={14} />
            </span>
            <code className="composer-command-chip__name">{activeCommand.command}</code>
            <span className="composer-command-chip__label">{activeCommand.label}</span>
            <span className="composer-command-chip__hint">
              {commandQuery ? 'Press send to generate' : 'Add a topic, then send'}
            </span>
            <button
              type="button"
              className="composer-command-chip__remove"
              aria-label={`Remove ${activeCommand.command}`}
              title="Remove command"
              onClick={() => {
                const next = removeLeadingCommand(value, activeCommand.command);
                setValue(next);
                requestAnimationFrame(() => {
                  const textarea = textareaRef.current;
                  if (!textarea) return;
                  textarea.focus();
                  textarea.setSelectionRange(next.length, next.length);
                });
              }}
            >
              ×
            </button>
          </div>
        )}

        {slash && (
          <div className="slash-command-popup" role="listbox" aria-label="Slash commands">
            <div className="slash-command-head">
              <span className="slash-command-head__title">Commands</span>
              <span className="slash-command-head__query">
                {slash.query ? `/${slash.query}` : 'Start typing to filter'}
              </span>
            </div>
            {slashMatches.length === 0 && (
              <div className="agent-mention-empty">No matching commands</div>
            )}
            {slashMatches.map((command, index) => (
              <div
                key={command.id}
                role="option"
                aria-selected={index === slashIndex}
                className={`slash-command-item${index === slashIndex ? " selected" : ""}`}
                onMouseDown={(event) => {
                  event.preventDefault();
                  applySlash(command);
                }}
                onMouseEnter={() => setSlashIndex(index)}
              >
                <span className={`slash-command-icon slash-command-icon--${command.artifact ?? (command.mode ? 'mode' : 'skill')}`}>
                  <SlashCommandIcon command={command} />
                </span>
                <span className="slash-command-info">
                  <span className="slash-command-top">
                    <span className="slash-command-name">{command.command}</span>
                    <span className="slash-command-label">{command.label}</span>
                  </span>
                  <span className="slash-command-desc">{command.description}</span>
                </span>
                <span className="slash-command-badge">{commandBadge(command)}</span>
              </div>
            ))}
            <div className="slash-command-foot">
              <span><kbd>↑</kbd><kbd>↓</kbd> navigate</span>
              <span><kbd>↵</kbd> insert</span>
              <span><kbd>esc</kbd> close</span>
            </div>
          </div>
        )}

        {mention && (
          <div className="agent-mention-popup">
            <div className="agent-mention-header">Call an agent</div>
            {mentionMatches.length === 0 && (
              <div className="agent-mention-empty">No matching agents</div>
            )}
            {mentionMatches.map((a, i) => (
              <div
                key={a.id}
                className={`agent-mention-item${i === mentionIndex ? " selected" : ""}`}
                onMouseDown={(e) => {
                  e.preventDefault();
                  applyMention(a.name);
                }}
                onMouseEnter={() => setMentionIndex(i)}
              >
                <AgentAvatar
                  config={a.avatar_config}
                  type={a.avatar_type === 'upload' ? 'upload' : 'bot'}
                  upload={a.avatar_upload}
                  state={botStateFor(a)}
                  size={20}
                />
                <span className="agent-mention-name">
                  {a.display_name || a.name}
                  <span className="agent-mention-handle">@{a.name}</span>
                </span>
              </div>
            ))}
          </div>
        )}

        <ComposerCaption />
        <PromptInputTextarea
          id="chat-input"
          ref={textareaRef}
          rows={1}
          aria-label="Chat message"
          placeholder={composerPlaceholder}
          value={value}
          onChange={(e) => {
            setValue(e.target.value);
            const cursor = e.currentTarget.selectionStart ?? e.target.value.length;
            updateMention(e.target.value, cursor);
            updateSlash(e.target.value, cursor);
          }}
          onSelect={(e) => updateSelection(e.currentTarget)}
          onMouseUp={(e) => updateSelection(e.currentTarget)}
          onKeyUp={(e) => updateSelection(e.currentTarget)}
          onKeyDown={handleKeyDown}
        />

        <div className="composer-footer">
          <Popover
            ariaLabel="Composer tools"
            align="start"
            placement="up"
            className="composer-plus-menu"
            trigger={
              <button
                type="button"
                className="composer-add-btn"
                aria-label="Attach files and tools"
                title="Attach files and tools"
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") event.stopPropagation();
                }}
              >
                <AppIcon name="plus" size={16} />
              </button>
            }
          >
            {(close) => (
              <>
                <button
                  type="button"
                  className="composer-menu-item"
                  onClick={() => {
                    openFilePicker();
                    close();
                  }}
                >
                  <AppIcon name="paperclip" size={16} />
                  <span className="composer-menu-item__label">Attach files</span>
                </button>
                <button
                  type="button"
                  className="composer-menu-item"
                  disabled={captureBusy !== null || isGenerating}
                  onClick={() => {
                    void captureClipboard();
                    close();
                  }}
                >
                  {captureBusy === "clipboard" ? (
                    <Spinner size={16} decorative />
                  ) : (
                    <AppIcon name="clipboard" size={16} />
                  )}
                  <span className="composer-menu-item__label">Paste from clipboard</span>
                </button>
                <button
                  type="button"
                  className="composer-menu-item"
                  disabled={captureBusy !== null || isGenerating}
                  onClick={() => {
                    void captureScreenshot();
                    close();
                  }}
                >
                  {captureBusy === "screenshot" ? (
                    <Spinner size={16} decorative />
                  ) : (
                    <AppIcon name="camera" size={16} />
                  )}
                  <span className="composer-menu-item__label">Capture screen</span>
                </button>
                <button
                  type="button"
                  className="composer-menu-item"
                  disabled={coaching || isGenerating || !value.trim()}
                  onClick={() => {
                    void applyCoachedPrompt("all");
                    close();
                  }}
                >
                  {coaching ? (
                    <Spinner size={16} decorative />
                  ) : (
                    <AppIcon name="spark" size={16} />
                  )}
                  <span className="composer-menu-item__label">Improve prompt</span>
                </button>
                <button
                  type="button"
                  className="composer-menu-item"
                  onClick={() => {
                    openChatTool("research");
                    close();
                  }}
                >
                  <AppIcon name="research" size={16} />
                  <span className="composer-menu-item__label">Saved research</span>
                </button>
                <span className="composer-menu-sep" aria-hidden="true" />
                <button
                  type="button"
                  role="switch"
                  aria-checked={webSearch}
                  className="composer-menu-item composer-menu-item--switch"
                  onClick={() => setWebSearch((next) => !next)}
                >
                  <AppIcon name="globe" size={16} />
                  <span className="composer-menu-item__label">Use web search</span>
                  <span className={`composer-switch${webSearch ? " is-on" : ""}`} aria-hidden="true">
                    <span className="composer-switch__knob" />
                  </span>
                </button>
              </>
            )}
          </Popover>

          {chatMode === "llm" && activeView !== "agents" && (
            <>
            <div className="moe-toggle-wrapper">
              <button
                ref={moeBtnRef}
                type="button"
                className={`moe-toggle-btn${isAdvancedMode ? " moe-active" : ""}`}
                onClick={() => setMoePopupOpen(!moePopupOpen)}
              >
                <span className="moe-btn-label">
                  {modeLabel}
                </span>
                <svg
                  className="moe-btn-chevron"
                  width="10"
                  height="10"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.5"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <polyline points="6 9 12 15 18 9" />
                </svg>
              </button>
              {moePopupOpen && popupPos && createPortal(
                <div
                  className="moe-popup"
                  ref={moePopupRef}
                  style={{
                    position: "fixed",
                    top: popupPos.top !== undefined ? `${popupPos.top}px` : "auto",
                    bottom: popupPos.bottom !== undefined ? `${popupPos.bottom}px` : "auto",
                    left: `${popupPos.left}px`,
                    zIndex: 999999,
                  }}
                >
                  <div
                    className="moe-popup-option"
                    onClick={() => {
                      handleSubModeChange("default");
                      setMoePopupOpen(false);
                    }}
                  >
                    <div className="moe-popup-option-info">
                      <span className="moe-popup-option-name">Default</span>
                      <span className="moe-popup-option-desc">
                        Standard LLM chat — single model
                      </span>
                    </div>
                    {llmSubMode === "default" && (
                      <svg
                        className="moe-popup-check"
                        width="14"
                        height="14"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2.5"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      >
                        <polyline points="20 6 9 17 4 12" />
                      </svg>
                    )}
                  </div>
                  <div
                    className="moe-popup-option"
                    onClick={() => {
                      handleSubModeChange("moe");
                    }}
                  >
                    <div className="moe-popup-option-info">
                      <span className="moe-popup-option-name">
                        Mixture of Experts
                      </span>
                      <span className="moe-popup-option-desc">
                        4 parallel agents with tool access
                      </span>
                    </div>
                    {llmSubMode === "moe" && (
                      <svg
                        className="moe-popup-check"
                        width="14"
                        height="14"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2.5"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      >
                        <polyline points="20 6 9 17 4 12" />
                      </svg>
                    )}
                  </div>
                  <div
                    className="moe-popup-option"
                    onClick={() => {
                      handleSubModeChange("deep_research");
                      setMoePopupOpen(false);
                    }}
                  >
                    <div className="moe-popup-option-info">
                      <span className="moe-popup-option-name">Deep Research</span>
                      <span className="moe-popup-option-desc">
                        Plan, research in parallel, then write a cited report
                      </span>
                    </div>
                    {llmSubMode === "deep_research" && (
                      <svg
                        className="moe-popup-check"
                        width="14"
                        height="14"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2.5"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      >
                        <polyline points="20 6 9 17 4 12" />
                      </svg>
                    )}
                  </div>

                  {llmSubMode === "moe" && (
                    <div className="moe-popup-models">
                      <div className="moe-popup-field">
                        <label className="moe-popup-label">Orchestrator</label>
                        <div className="moe-popup-hint">Plans and synthesizes results</div>
                        <div className="moe-popup-model-list">
                          {modelsLoading ? (
                            <LoadingSpinner size="sm" text="Loading models..." className="moe-popup-loading" />
                          ) : (
                            sortedModels.map((m) => (
                              <div
                                key={m.model_id}
                                className={`moe-popup-model-item${(orchestratorModel || currentModel) === m.model_id ? " selected" : ""}`}
                                onClick={() => {
                                  setOrchestratorModel(m.model_id);
                                  api.config
                                    .setMoe({ moe_orchestrator_model: m.model_id }, scope)
                                    .catch(() => {});
                                }}
                              >
                                <span className="moe-popup-model-name">
                                  {m.display_name || m.model_id}
                                </span>
                                <span className="moe-popup-model-size">
                                  {isOnline(m) ? "online" : m.size_gb ? `${m.size_gb}GB` : m.parameter_size || ""}
                                </span>
                              </div>
                            ))
                          )}
                        </div>
                      </div>
                      <div className="moe-popup-field">
                        <label className="moe-popup-label">Worker</label>
                        <div className="moe-popup-hint">Runs the expert agents in parallel</div>
                        <div className="moe-popup-model-list">
                          {modelsLoading ? (
                            <LoadingSpinner size="sm" text="Loading models..." className="moe-popup-loading" />
                          ) : (
                            sortedModels.map((m) => (
                              <div
                                key={m.model_id}
                                className={`moe-popup-model-item${(workerModel || currentModel) === m.model_id ? " selected" : ""}`}
                                onClick={() => {
                                  setWorkerModel(m.model_id);
                                  api.config
                                    .setMoe({ moe_worker_model: m.model_id }, scope)
                                    .catch(() => {});
                                }}
                              >
                                <span className="moe-popup-model-name">
                                  {m.display_name || m.model_id}
                                </span>
                                <span className="moe-popup-model-size">
                                  {isOnline(m) ? "online" : m.size_gb ? `${m.size_gb}GB` : m.parameter_size || ""}
                                </span>
                              </div>
                            ))
                          )}
                        </div>
                      </div>
                    </div>
                  )}
                </div>,
                document.body
              )}
            </div>
            </>
          )}

          {agentModel ? (
            <ModelPicker
              value={agentModel.value}
              placeholder="Choose model"
              variant="composer"
              placement="up"
              onChange={(model, provider) =>
                agentModel.onChange(model, provider || agentModel.provider)
              }
            />
          ) : activeView === "agents" ? (
            <ModelPicker
              value={selectedAgent?.model || ""}
              placeholder="Choose model"
              variant="composer"
              placement="up"
              onChange={(model, provider) => {
                if (!selectedAgentId) return;
                const nextProvider = provider || selectedAgent?.provider || "ollama";
                void api.agents
                  .update(selectedAgentId, { model, provider: nextProvider })
                  .then(() => window.dispatchEvent(new CustomEvent("palimind:agents-changed")))
                  .catch(() => undefined);
              }}
            />
          ) : (
            <ModelSwitcher />
          )}

          <PromptInputActions className="prompt-composer-actions">
            {isRecording && (
              <span className="mic-listening" role="status" aria-live="polite">
                <MicWave levelRef={levelRef} active={isRecording} />
                Listening…
              </span>
            )}
            <PromptInputAction
              tooltip={
                isTranscribing
                  ? "Transcribing…"
                  : isRecording
                    ? "Stop recording"
                    : "Voice input"
              }
            >
              <button
                type="button"
                className={`mic-btn${isRecording ? " active" : ""}${isTranscribing ? " processing" : ""}`}
                aria-label={isRecording ? "Stop recording" : "Voice input"}
                title={isRecording ? "Stop recording" : "Voice input"}
                disabled={isTranscribing}
                onClick={() => (isRecording ? stopRecording() : startRecording())}
              >
                {isTranscribing ? (
                  <Spinner size={16} decorative />
                ) : (
                  <AppIcon name="mic" size={16} />
                )}
              </button>
            </PromptInputAction>
            <PromptInputAction
              tooltip={showStop ? "Stop generation" : "Send message"}
            >
              <Button
                id="btn-send"
                type="button"
                variant="ghost"
                size="icon"
                aria-label={showStop ? "Stop generating" : "Send message"}
                className={`send-btn${showStop ? " animating-stop" : ""}`}
                disabled={!showStop && sendDisabled}
                onClick={() => {
                  if (showStop) {
                    if (onStop) onStop();
                    else stopStream();
                  } else {
                    handleSend();
                  }
                }}
              >
                {showStop ? (
                  <AppIcon name="stop" size={16} className="stop-icon" />
                ) : (
                  <AppIcon name="arrow-up" size={16} className="send-icon" />
                )}
              </Button>
            </PromptInputAction>
          </PromptInputActions>
        </div>
      </PromptInput>

      <OfficeExportWatcher job={officeJob} onDone={() => setOfficeJob(null)} />
      <DataModeDialog file={dataFile} onClose={() => setDataFile(null)} />
    </div>
  );
}

// No props: memo keeps the composer from re-rendering when ChatArea re-renders
// on every streamed token. It still updates from AppContext on its own.
export default memo(InputArea);
