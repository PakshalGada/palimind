import AgentAvatar from '../../../../app/AgentAvatar';
import {
  botStateForV2,
  configFromV2Avatar,
  type AgentAvatarV2,
  type AgentStatusV2Like,
} from '../../../../bots/config';

/**
 * The plush "bots" avatar for an Agent OS v2 agent.
 *
 * v2 stores the bot options in a free-form `avatar` dict; this wrapper is the
 * single place that translates it into the vendored canvas library's props.
 */
export default function AgentBotAvatar({
  avatar,
  status,
  size = 26,
  interactive = false,
  paused = false,
  className,
}: {
  avatar?: AgentAvatarV2 | Record<string, unknown> | null;
  status?: AgentStatusV2Like | string;
  size?: number;
  interactive?: boolean;
  paused?: boolean;
  className?: string;
}) {
  const resolved = configFromV2Avatar(avatar);
  return (
    <span className={className ? `a2-bot-avatar ${className}` : 'a2-bot-avatar'}>
      <AgentAvatar
        config={resolved.config}
        type={resolved.kind}
        upload={resolved.upload}
        size={size}
        state={botStateForV2(status)}
        interactive={interactive && resolved.kind !== 'upload'}
        paused={paused}
      />
    </span>
  );
}
