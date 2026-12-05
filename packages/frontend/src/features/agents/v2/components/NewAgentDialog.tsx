import { useEffect, useState } from 'react';
import { BOT_PRESETS, v2AvatarFromConfig, type BotAvatarConfig } from '../../../../bots/config';
import { Button, Dialog, Field, Select, TextArea, TextInput } from '../../../../ui/primitives';
import AvatarPresetPicker from './AvatarPresetPicker';
import ModelPicker from './ModelPicker';
import { useAgentsV2, createAgent, closeNewAgent } from '../store/agentsStore';
import type { NewAgentPayloadV2 } from '../types';

const ROLE_PRESETS: Record<string, { role: string; instructions: string; pack: string }> = {
  research: {
    role: 'Research analyst',
    instructions:
      'Monitor sources, read carefully, and produce concise briefs with citations. Ask before sending anything externally.',
    pack: 'research',
  },
  ops: {
    role: 'Ops assistant',
    instructions:
      'Keep the workspace organized, track open work, and prepare clear summaries of what needs attention.',
    pack: 'auto',
  },
  engineering: {
    role: 'Engineering partner',
    instructions:
      'Read the codebase, make small verified changes, run the relevant checks, and report what changed.',
    pack: 'code',
  },
  finance: {
    role: 'Finance analyst',
    instructions:
      'Read tables and documents, reconcile figures, and produce short memos that show their sources.',
    pack: 'data',
  },
};

/** A themed plush bot for each role preset (indexes follow BOT_PRESETS). */
const PRESET_AVATAR: Record<string, BotAvatarConfig> = {
  research: BOT_PRESETS[2].config, // Nova — star
  ops: BOT_PRESETS[1].config, // Pixel — droid
  engineering: BOT_PRESETS[6].config, // Milo — mech
  finance: BOT_PRESETS[7].config, // Luna — drop
};
const DEFAULT_AVATAR: BotAvatarConfig = BOT_PRESETS[3].config; // Pip — clover

function slug(value: string): string {
  return value
    .trim()
    .toLowerCase()
    .replace(/[^\w-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64);
}

export default function NewAgentDialog() {
  const state = useAgentsV2();
  const [displayName, setDisplayName] = useState('');
  const [role, setRole] = useState('');
  const [instructions, setInstructions] = useState('');
  const [provider, setProvider] = useState('ollama');
  const [model, setModel] = useState('');
  const [autonomy, setAutonomy] = useState('ask');
  const [pack, setPack] = useState('research');
  const [avatarConfig, setAvatarConfig] = useState<BotAvatarConfig>(DEFAULT_AVATAR);

  useEffect(() => {
    if (!state.newAgentOpen) return;
    const preset = ROLE_PRESETS[state.newAgentPreset];
    setDisplayName(preset?.role || '');
    setRole(preset?.role || '');
    setInstructions(preset?.instructions || '');
    setPack(preset?.pack || 'research');
    setProvider('ollama');
    setModel('');
    setAutonomy('ask');
    setAvatarConfig(PRESET_AVATAR[state.newAgentPreset] || DEFAULT_AVATAR);
  }, [state.newAgentOpen, state.newAgentPreset]);

  const submit = async () => {
    const name = displayName.trim();
    if (!name) return;
    const payload: NewAgentPayloadV2 = {
      name: slug(name),
      display_name: name,
      role: role.trim(),
      instructions: instructions.trim(),
      avatar: v2AvatarFromConfig(avatarConfig),
      model: { provider, model: model.trim(), effort: 'auto' },
      policy: { autonomy },
      capabilities: { tool_packs: [pack] },
    };
    await createAgent(payload);
  };

  return (
    <Dialog
      open={state.newAgentOpen}
      onClose={closeNewAgent}
      title="Hire a teammate"
      subtitle="A local agent with its own instructions, model and permissions."
      width={620}
      footer={
        <>
          <Button variant="ghost" onClick={closeNewAgent}>
            Cancel
          </Button>
          <Button
            variant="primary"
            onClick={() => void submit()}
            disabled={!displayName.trim() || state.creating}
            aria-busy={state.creating}
          >
            {state.creating ? 'Creating…' : 'Create agent'}
          </Button>
        </>
      }
    >
      <div className="a2-form">
        {state.error && <div className="a2-form__error">{state.error}</div>}
        <div className="a2-form__row">
          <Field label="Name">
            <TextInput
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
              placeholder="Research"
              autoFocus
            />
          </Field>
          <Field label="Role">
            <TextInput
              value={role}
              onChange={(event) => setRole(event.target.value)}
              placeholder="Research analyst"
            />
          </Field>
        </div>
        <Field label="Instructions" hint="How it should work, and what good looks like.">
          <TextArea
            value={instructions}
            onChange={(event) => setInstructions(event.target.value)}
            rows={4}
            placeholder="Monitor the papers folder, summarise what changed, and ask before sending anything."
          />
        </Field>
        <div className="a2-form__row a2-form__row--three">
          <Field label="Provider">
            <Select value={provider} onChange={(event) => setProvider(event.target.value)}>
              <option value="ollama">Ollama (local)</option>
              <option value="opencode">OpenCode</option>
            </Select>
          </Field>
          <Field label="Model" hint="Provider catalog, refreshed daily.">
            <ModelPicker provider={provider} value={model} onChange={setModel} placeholder="qwen3.5:9b" />
          </Field>
          <Field label="Autonomy">
            <Select value={autonomy} onChange={(event) => setAutonomy(event.target.value)}>
              <option value="ask">Ask before risky actions</option>
              <option value="act">Act within policy</option>
            </Select>
          </Field>
        </div>
        <Field label="Tools">
          <Select value={pack} onChange={(event) => setPack(event.target.value)}>
            <option value="research">Research</option>
            <option value="code">Code</option>
            <option value="data">Data</option>
            <option value="web">Web</option>
            <option value="desktop">Desktop</option>
            <option value="auto">Everything</option>
          </Select>
        </Field>
        <Field label="Avatar" hint="Plush bot avatars from the bots library. Pick one or shuffle.">
          <AvatarPresetPicker value={avatarConfig} onChange={setAvatarConfig} size={64} />
        </Field>
      </div>
    </Dialog>
  );
}
