import { useEffect, useState } from 'react';
import { BOT_PRESETS, v2AvatarFromConfig, type BotAvatarConfig } from '../../../../bots/config';
import { Button, Dialog, Field, Select, TextArea, TextInput } from '../../../../ui/primitives';
import AvatarPresetPicker from './AvatarPresetPicker';
import ModelPicker from './ModelPicker';
import { agentsV2Api } from '../api/agentsApi';
import { loadModelCatalog } from '../modelCatalog';
import { AGENT_PRESETS, agentPreset, DEFAULT_AGENT_PRESET } from '../presets';
import { useAgentsV2, createAgent, closeNewAgent } from '../store/agentsStore';
import type { NewAgentPayloadV2 } from '../types';

const DEFAULT_AVATAR: BotAvatarConfig = BOT_PRESETS[3].config; // Pip — clover
const FALLBACK_PROVIDERS = ['ollama', 'opencode'];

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
  const [providers, setProviders] = useState<string[]>([]);
  const [model, setModel] = useState('');
  const [autonomy, setAutonomy] = useState('ask');
  const [pack, setPack] = useState('research');
  const [avatarConfig, setAvatarConfig] = useState<BotAvatarConfig>(DEFAULT_AVATAR);

  const applyPreset = (preset: typeof DEFAULT_AGENT_PRESET) => {
    setDisplayName(preset.name);
    setRole(preset.role);
    setInstructions(preset.instructions);
    setPack(preset.pack);
    setAutonomy(preset.autonomy);
    setAvatarConfig({ ...preset.avatar });
  };

  useEffect(() => {
    if (!state.newAgentOpen) return;
    const preset = agentPreset(state.newAgentPreset);
    if (preset) {
      applyPreset(preset);
    } else {
      setDisplayName('');
      setRole('');
      setInstructions('');
      setPack('research');
      setAutonomy('ask');
      setAvatarConfig(DEFAULT_AVATAR);
    }
    setModel('');
    setProvider('ollama');
  }, [state.newAgentOpen, state.newAgentPreset]);

  // Make a new agent usable immediately: prefer an available provider and
  // select a concrete model from its catalog instead of leaving the model
  // blank (which renders the agent "setup needed" on first open).
  useEffect(() => {
    if (!state.newAgentOpen) return;
    let cancelled = false;
    agentsV2Api
      .providers()
      .then((data) => {
        if (cancelled) return;
        const available = (data.providers || [])
          .filter((item) => item.available)
          .map((item) => item.id);
        setProviders(available);
        setProvider((current) =>
          available.length === 0 || available.includes(current) ? current : available[0],
        );
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [state.newAgentOpen]);

  useEffect(() => {
    if (!state.newAgentOpen) return;
    let cancelled = false;
    loadModelCatalog(provider)
      .then((models) => {
        if (cancelled || models.length === 0) return;
        setModel((current) => {
          if (current && models.some((item) => item.id === current)) return current;
          const first = models.find((item) => item.provider === provider) ?? models[0];
          return first?.id || current;
        });
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [state.newAgentOpen, provider]);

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

  const providerOptions = providers.length > 0 ? providers : FALLBACK_PROVIDERS;

  return (
    <Dialog
      open={state.newAgentOpen}
      onClose={closeNewAgent}
      title="Hire a teammate"
      subtitle="One agent, one conversation. It keeps its own memory and files."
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
        <Field label="Start from a role" hint="Picking one fills in a real charter and the right tools.">
          <div className="a2-preset-picker" role="list">
            {AGENT_PRESETS.map((preset) => {
              const active = displayName === preset.name;
              return (
                <button
                  key={preset.id}
                  type="button"
                  role="listitem"
                  className={`a2-preset-chip${active ? ' is-active' : ''}`}
                  onClick={() => applyPreset(preset)}
                >
                  <span className="a2-preset-chip__name">{preset.name}</span>
                  <span className="a2-preset-chip__role">{preset.role}</span>
                </button>
              );
            })}
          </div>
        </Field>
        <div className="a2-form__row">
          <Field label="Name">
            <TextInput
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
              placeholder="Nova"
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
            rows={6}
            placeholder="Monitor the papers folder, summarise what changed, and ask before sending anything."
          />
        </Field>
        <div className="a2-form__row a2-form__row--three">
          <Field label="Provider">
            <Select value={provider} onChange={(event) => setProvider(event.target.value)}>
              {providerOptions.map((id) => (
                <option key={id} value={id}>
                  {id === 'ollama' ? 'Ollama (local)' : id === 'opencode' ? 'OpenCode' : id}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Model" hint="Checked against the provider catalog.">
            <ModelPicker provider={provider} value={model} onChange={setModel} placeholder="Pick a model" />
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
            <option value="office">Office and documents</option>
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
