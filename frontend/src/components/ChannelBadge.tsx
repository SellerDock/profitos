import type { SalesChannel } from '../api/client'
import { channelLabel } from '../utils/channels'

export function ChannelBadge({ channel }: { channel?: SalesChannel }) {
  return (
    <span className="inline-flex shrink-0 rounded-full border border-slate-200 bg-white px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-600">
      {channelLabel(channel)}
    </span>
  )
}
