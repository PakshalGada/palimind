import { Shuffle } from 'lucide-react';
import AgentAvatar from '../../../../app/AgentAvatar';
import { BOT_PRESETS, randomBotConfig, type BotAvatarConfig } from '../../../../bots/config';
import { Button } from '../../../../ui/primitives';

/** Preset grid + shuffle for the plush bot avatars from the vendored bots library. */
export default function AvatarPresetPicker({
  value,
  onChange,
  size = 72,
}: {
  value: BotAvatarConfig;
  onChange: (config: BotAvatarConfig) => void;
  size?: number;
}) {
  return (
    <div className="a2-avatar">
      <div className="a2-avatar__preview">
        <AgentAvatar config={value} size={size} interactive />
      </div>
      <div className="a2-avatar__body">
        <div className="a2-avatar__presets" role="list" aria-label="Avatar presets">
          {BOT_PRESETS.map((preset) => {
            const active = preset.config.type === value.type && preset.config.color === value.color;
            return (
              <button
                key={preset.id}
                type="button"
                role="listitem"
                className={`a2-avatar__preset${active ? ' is-active' : ''}`}
                title={preset.name}
                aria-label={`Use ${preset.name}`}
                aria-pressed={active}
                onClick={() => onChange({ ...preset.config })}
              >
                <AgentAvatar config={preset.config} size={30} interactive={false} />
              </button>
            );
          })}
          <Button size="sm" variant="ghost" onClick={() => onChange(randomBotConfig())}>
            <Shuffle size={13} />
            Shuffle
          </Button>
        </div>
        <p className="a2-avatar__hint">
          Plush bot avatars from the vendored bots library. Animated locally.
        </p>
      </div>
    </div>
  );
}
