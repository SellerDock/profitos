import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { importApi } from '../api/client'
import { syncHealthMessage } from '../utils/syncHealth'

export default function SyncHealthBanner() {
  const { data, isError } = useQuery({ queryKey: ['import-status'], queryFn: importApi.status, refetchInterval: 300_000 })
  const message = !isError && data ? syncHealthMessage(data) : null
  if (!message) return null
  if (message.kind === 'ok') return <p className="text-xs text-slate-500">{message.text}</p>
  return <div className="rounded border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
    {message.entries.map(entry => <p key={entry.accountId} className="min-w-0 break-words">
      {entry.text} <Link className="font-semibold underline" to={entry.link}>{entry.link === '/import' ? 'Synchronizacja' : 'Pakiety'}</Link>
    </p>)}
  </div>
}
