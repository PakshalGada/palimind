import { useEffect, useMemo, useState } from 'react';
import {
  configFromV2Avatar,
  v2AvatarFromConfig,
  type BotAvatarConfig,
} from '../../../../bots/config';
import { AppIcon } from '../../../../ui/AppIcon';
import {
  Button,
  Field,
  Input,
  ProgressBar,
  Select,
  TextArea,
} from '../../../../ui/primitives';
import {
  addMemory,
  archiveAgent,
  confirmMemory,
  deleteMemory,
  dismissMemory,
  openIndex,
  refreshMemory,
  saveAgentSettings,
  useAgentsV2,
} from '../store/agentsStore';
import { agentsV2Api } from '../api/agentsApi';
import AvatarPresetPicker from '../components/AvatarPresetPicker';
import ModelPicker from '../components/ModelPicker';
import TransferPanelV2 from './TransferPanelV2';
import type {
  AgentSettingsV2,
  MemoryItemV2,
  PolicyDecisionV2,
  PolicyMatrixRowV2,
  ProviderAccountV2,
} from '../types';

const ACTION_LABELS: Record<string, string> = {
  read_local: 'Read workspace files',
  write_local: 'Write workspace files',
  exec_local: 'Run shell / Python',
  network_read: 'Read the web',
  network_write: 'Write to the web',
  external_send: 'Send email / message',
  spend: 'Spend money',
  desktop_observe: 'Observe desktop',
  desktop_control: 'Control desktop',
  delete: 'Delete files',
};

function splitList(value: string): string[] {
  return value
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);
}

export default function AgentSettingsV2({
  agentId,
  settings,
  loading,
}: {
  agentId: string;
  settings: AgentSettingsV2 | null;
  loading: boolean;
}) {
  const state = useAgentsV2();
  const [displayName, setDisplayName] = useState('');
  const [role, setRole] = useState('');
  const [description, setDescription] = useState('');
  const [instructions, setInstructions] = useState('');
  const [personality, setPersonality] = useState('');
  const [successCriteria, setSuccessCriteria] = useState('');
  const [provider, setProvider] = useState('ollama');
  const [model, setModel] = useState('');
  const [effort, setEffort] = useState('auto');
  const [avatarConfig, setAvatarConfig] = useState<BotAvatarConfig>({});
  const [accountId, setAccountId] = useState('');
  const [accounts, setAccounts] = useState<ProviderAccountV2[]>([]);
  const [packs, setPacks] = useState('');
  const [tools, setTools] = useState('');
  const [skills, setSkills] = useState('');
  const [mcpServers, setMcpServers] = useState('');
  const [deskProfile, setDeskProfile] = useState('shared');
  const [workspaceDir, setWorkspaceDir] = useState('');
  const [memoryScope, setMemoryScope] = useState('agent');
  const [autonomy, setAutonomy] = useState('ask');
  const [maxConcurrent, setMaxConcurrent] = useState(1);
  const [costBudget, setCostBudget] = useState(0);
  const [tokenBudget, setTokenBudget] = useState(0);
  const [minuteBudget, setMinuteBudget] = useState(0);
  const [runBudget, setRunBudget] = useState(0);
  const [matrix, setMatrix] = useState<Record<string, PolicyDecisionV2>>({});
  const [newMemory, setNewMemory] = useState('');
  const [memoryType, setMemoryType] = useState('fact');

  useEffect(() => {
    void refreshMemory(agentId);
  }, [agentId]);

  useEffect(() => {
    let cancelled = false;
    void agentsV2Api
      .providerAccounts(provider)
      .then((data) => {
        if (!cancelled) setAccounts(data.accounts || []);
      })
      .catch(() => {
        if (!cancelled) setAccounts([]);
      });
    return () => {
      cancelled = true;
    };
  }, [provider]);

  useEffect(() => {
    if (!settings) return;
    const data = settings.agent;
    setDisplayName(data.display_name || data.name);
    setRole(data.role || '');
    setDescription(data.description || '');
    setInstructions(data.charter.instructions || '');
    setPersonality(data.charter.personality || '');
    setSuccessCriteria(data.charter.success_criteria || '');
    setProvider(data.model.provider);
    setModel(data.model.model);
    setAvatarConfig(configFromV2Avatar(data.avatar).config);
    setEffort(data.model.effort || 'auto');
    setAccountId(data.model.account_id || '');
    setPacks(data.capabilities.tool_packs.join(', '));
    setTools(data.capabilities.tools.join(', '));
    setSkills(data.capabilities.skills.join(', '));
    setMcpServers(data.capabilities.mcp_servers.join(', '));
    setDeskProfile(data.capabilities.desk_profile || 'shared');
    setWorkspaceDir(data.workspace.dir || '');
    setMemoryScope(data.memory_scope || 'agent');
    setAutonomy(settings.policy.autonomy || 'ask');
    setMaxConcurrent(settings.policy.max_concurrent || 1);
    setCostBudget(Number(settings.policy.budgets.cost || 0));
    setTokenBudget(Number(settings.policy.budgets.tokens || 0));
    setMinuteBudget(Number(settings.policy.budgets.minutes || 0));
    setRunBudget(Number(settings.policy.budgets.runs_per_day || 0));
    setMatrix(
      Object.fromEntries(
        settings.policy.matrix.map((row) => [row.action_class, row.decision]),
      ),
    );
  }, [settings, agentId]);

  const usage = settings?.usage;
  const audit = settings?.policy.audit || [];
  const memoryStore = state.memory[agentId];
  const memory: MemoryItemV2[] = memoryStore?.memory || settings?.memory || [];
  const learning: MemoryItemV2[] = memoryStore?.learning || [];

  const save = async () => {
    const policyMatrix: PolicyMatrixRowV2[] = (settings?.policy.matrix || []).map((row) => ({
      ...row,
      decision: matrix[row.action_class] || row.decision,
    }));
    await saveAgentSettings(
      agentId,
      {
        display_name: displayName,
        role,
        description,
        avatar: v2AvatarFromConfig(avatarConfig),
        memory_scope: memoryScope,
        charter: {
          instructions,
          personality,
          success_criteria: successCriteria,
        },
        model: { provider, model, effort, account_id: accountId },
        capabilities: {
          tool_packs: splitList(packs),
          tools: splitList(tools),
          skills: splitList(skills),
          mcp_servers: splitList(mcpServers),
          desk_profile: deskProfile,
        },
        workspace: { dir: workspaceDir },
      },
      {
        autonomy,
        max_concurrent: maxConcurrent,
        budgets: {
          cost: costBudget,
          tokens: tokenBudget,
          minutes: minuteBudget,
          runs_per_day: runBudget,
        },
        matrix: policyMatrix,
      },
    );
  };

  const actionRows = useMemo(() => settings?.policy.matrix || [], [settings]);

  if (!settings) {
    return (
      <div className="a2-home">
        <p className="a2-section__empty">
          {loading ? 'Loading settings…' : 'Settings are unavailable.'}
        </p>
      </div>
    );
  }

  return (
    <div className="a2-settings">
      <div className="a2-settings__head">
        <div>
          <p className="a2-eyebrow">Settings</p>
          <h2 className="a2-settings__title">{displayName || 'Agent'}</h2>
          <p className="a2-subtitle">
            Charter, model, capabilities and the policy matrix. Risky actions are evaluated
            before a tool runs.
          </p>
        </div>
        <div className="a2-settings__actions">
          <Button size="sm" variant="ghost" onClick={openIndex}>Cancel</Button>
          <Button size="sm" variant="primary" onClick={() => void save()} disabled={state.savingSettings}>
            {state.savingSettings ? 'Saving…' : 'Save changes'}
          </Button>
        </div>
      </div>

      {state.error && <div className="a2-banner a2-banner--error">{state.error}</div>}

      <section className="a2-settings__section">
        <h3 className="a2-panel__title">Charter</h3>
        <div className="a2-settings__row">
          <Field label="Display name">
            <Input value={displayName} onChange={(event) => setDisplayName(event.target.value)} />
          </Field>
          <Field label="Role">
            <Input value={role} onChange={(event) => setRole(event.target.value)} />
          </Field>
        </div>
        <Field label="Description">
          <Input value={description} onChange={(event) => setDescription(event.target.value)} />
        </Field>
        <Field label="Instructions">
          <TextArea value={instructions} onChange={(event) => setInstructions(event.target.value)} rows={4} />
        </Field>
        <div className="a2-settings__row">
          <Field label="Manner">
            <Input value={personality} onChange={(event) => setPersonality(event.target.value)} />
          </Field>
          <Field label="Success criteria">
            <Input value={successCriteria} onChange={(event) => setSuccessCriteria(event.target.value)} />
          </Field>
        </div>
      </section>

      <section className="a2-settings__section">
        <h3 className="a2-panel__title">Avatar</h3>
        <AvatarPresetPicker value={avatarConfig} onChange={setAvatarConfig} size={72} />
      </section>

      <section className="a2-settings__section">
        <h3 className="a2-panel__title">Model</h3>
        <div className="a2-settings__row a2-settings__row--three">
          <Field label="Provider">
            <Select value={provider} onChange={(event) => setProvider(event.target.value)}>
              <option value="ollama">Ollama</option>
              <option value="opencode">OpenCode</option>
              <option value="openai">OpenAI-compatible</option>
            </Select>
          </Field>
          <Field label="Model" hint="Provider catalog, refreshed daily.">
            <ModelPicker provider={provider} value={model} onChange={setModel} />
          </Field>
          <Field label="Effort">
            <Select value={effort} onChange={(event) => setEffort(event.target.value)}>
              <option value="auto">Auto</option>
              <option value="minimal">Minimal</option>
              <option value="standard">Standard</option>
              <option value="high">High</option>
            </Select>
          </Field>
          <Field label="Account">
            <Select value={accountId} onChange={(event) => setAccountId(event.target.value)}>
              <option value="">Provider sign-in</option>
              {accounts.map((account) => (
                <option key={account.id} value={account.id}>
                  {account.label}
                  {account.key_last4 ? ` · …${account.key_last4}` : ''}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        {settings && !settings.readiness.ready && (
          <p className="a2-settings__warn">{settings.readiness.issues.join(' ')}</p>
        )}
      </section>

      <section className="a2-settings__section">
        <h3 className="a2-panel__title">Capabilities</h3>
        <div className="a2-settings__row">
          <Field label="Tool packs" hint="Comma separated: research, code, data, web, desktop, auto.">
            <Input value={packs} onChange={(event) => setPacks(event.target.value)} />
          </Field>
          <Field label="Desk profile">
            <Input value={deskProfile} onChange={(event) => setDeskProfile(event.target.value)} />
          </Field>
        </div>
        <Field label="Explicit tools">
          <Input value={tools} onChange={(event) => setTools(event.target.value)} />
        </Field>
        <div className="a2-settings__row">
          <Field label="Skills">
            <Input value={skills} onChange={(event) => setSkills(event.target.value)} />
          </Field>
          <Field label="MCP servers">
            <Input value={mcpServers} onChange={(event) => setMcpServers(event.target.value)} />
          </Field>
        </div>
      </section>

      <section className="a2-settings__section">
        <h3 className="a2-panel__title">Autonomy</h3>
        <div className="a2-settings__row a2-settings__row--three">
          <Field label="Mode">
            <Select value={autonomy} onChange={(event) => setAutonomy(event.target.value)}>
              <option value="ask">Ask before risky actions</option>
              <option value="act">Act within policy</option>
              <option value="off">Off (block risky actions)</option>
            </Select>
          </Field>
          <Field label="Max concurrent runs">
            <Input
              type="number"
              min={1}
              max={8}
              value={maxConcurrent}
              onChange={(event) => setMaxConcurrent(Number(event.target.value || 1))}
            />
          </Field>
        </div>

        <div className="a2-matrix" role="table" aria-label="Policy matrix">
          <div className="a2-matrix__head" role="row">
            <span role="columnheader">Action</span>
            <span role="columnheader">Allow</span>
            <span role="columnheader">Ask</span>
            <span role="columnheader">Block</span>
          </div>
          {actionRows.map((row) => (
            <div key={row.action_class} className="a2-matrix__row" role="row">
              <span role="cell">
                <span className="a2-matrix__label">{ACTION_LABELS[row.action_class] || row.action_class}</span>
                <span className="a2-mono">{row.action_class}</span>
              </span>
              {(['allow', 'ask', 'block'] as PolicyDecisionV2[]).map((decision) => (
                <label key={decision} className="a2-matrix__choice">
                  <input
                    type="radio"
                    name={`policy-${row.action_class}`}
                    checked={(matrix[row.action_class] || row.decision) === decision}
                    onChange={() =>
                      setMatrix((current) => ({ ...current, [row.action_class]: decision }))
                    }
                  />
                  <span>{decision}</span>
                </label>
              ))}
            </div>
          ))}
        </div>

        <div className="a2-settings__budgets">
          <Field label="Cost per day ($)">
            <Input type="number" min={0} step="0.01" value={costBudget} onChange={(event) => setCostBudget(Number(event.target.value || 0))} />
          </Field>
          <Field label="Tokens per day">
            <Input type="number" min={0} value={tokenBudget} onChange={(event) => setTokenBudget(Number(event.target.value || 0))} />
          </Field>
          <Field label="Minutes per day">
            <Input type="number" min={0} value={minuteBudget} onChange={(event) => setMinuteBudget(Number(event.target.value || 0))} />
          </Field>
          <Field label="Runs per day">
            <Input type="number" min={0} value={runBudget} onChange={(event) => setRunBudget(Number(event.target.value || 0))} />
          </Field>
        </div>
      </section>

      <section className="a2-settings__section">
        <h3 className="a2-panel__title">Workspace & memory</h3>
        <div className="a2-settings__row">
          <Field label="Workspace directory">
            <Input value={workspaceDir} onChange={(event) => setWorkspaceDir(event.target.value)} placeholder="Default per-agent workspace" />
          </Field>
          <Field label="Memory scope">
            <Select value={memoryScope} onChange={(event) => setMemoryScope(event.target.value)}>
              <option value="agent">Private to this agent</option>
              <option value="project">Project</option>
              <option value="global">Global</option>
              <option value="off">Off</option>
            </Select>
          </Field>
        </div>
      </section>

      <section className="a2-settings__section">
        <h3 className="a2-panel__title">Memory</h3>
        {learning.length > 0 && (
          <div className="a2-memory__learning">
            <p className="a2-settings__hint">Learned from your reviews — confirm or dismiss.</p>
            {learning.map((item) => (
              <div key={item.id} className="a2-memory__row">
                <span>{item.content}</span>
                <span className="a2-mono">{item.type}</span>
                <Button size="sm" onClick={() => void confirmMemory(agentId, item.id)}>Confirm</Button>
                <Button size="sm" variant="ghost" onClick={() => void dismissMemory(agentId, item.id)}>Dismiss</Button>
              </div>
            ))}
          </div>
        )}
        <div className="a2-memory__add">
          <Input
            value={newMemory}
            onChange={(event) => setNewMemory(event.target.value)}
            placeholder="Add a fact or preference"
          />
          <Select value={memoryType} onChange={(event) => setMemoryType(event.target.value)}>
            <option value="fact">Fact</option>
            <option value="preference">Preference</option>
            <option value="decision">Decision</option>
            <option value="contact">Contact</option>
          </Select>
          <Button
            size="sm"
            variant="primary"
            disabled={!newMemory.trim()}
            onClick={() => {
              void addMemory(agentId, { content: newMemory.trim(), type: memoryType });
              setNewMemory('');
            }}
          >
            Remember
          </Button>
        </div>
        {memory.length === 0 ? (
          <p className="a2-section__empty">Nothing remembered yet.</p>
        ) : (
          <ul className="a2-list">
            {memory.slice(0, 12).map((item) => (
              <li key={item.id} className="a2-list__item">
                <span>{item.content}</span>
                <span className="a2-mono">{item.type}</span>
                <span className="a2-mono">{item.status}</span>
                <button type="button" className="a2-link" onClick={() => void deleteMemory(agentId, item.id)}>
                  Forget
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="a2-settings__section">
        <h3 className="a2-panel__title">Usage today</h3>
        {usage ? (
          <>
            <ProgressBar
              value={usage.state.ratio}
              label={`${usage.usage.tokens} tokens · $${usage.usage.cost.toFixed(2)} · ${usage.usage.runs} runs · ${(usage.usage.cpu_ms / 1000).toFixed(1)}s CPU · ${(usage.usage.peak_memory_kb / 1024).toFixed(1)}MB peak`}
            />
            <p className="a2-settings__hint">
              {usage.state.reason || 'Within budget'} · {usage.state.decision}
            </p>
          </>
        ) : (
          <p className="a2-section__empty">No usage recorded today.</p>
        )}
        {audit.length > 0 && (
          <ul className="a2-list">
            {audit.slice(0, 6).map((entry) => (
              <li key={entry.id} className="a2-list__item">
                <span className="a2-mono">{entry.tool}</span>
                <span>{entry.action_class} · {entry.user_decision || entry.decision}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <TransferPanelV2 agentId={agentId} agentName={displayName || agentId} />

      <section className="a2-settings__section a2-settings__danger">
        <h3 className="a2-panel__title">Danger zone</h3>
        <div className="a2-settings__row">
          <p className="a2-section__empty">Archive hides the agent but keeps its work and run history.</p>
          <Button
            size="sm"
            variant="danger"
            onClick={() => {
              if (window.confirm(`Archive ${displayName || 'this agent'}?`)) {
                void archiveAgent(agentId);
              }
            }}
          >
            <AppIcon name="trash" size={13} />
            Archive agent
          </Button>
        </div>
      </section>
    </div>
  );
}
