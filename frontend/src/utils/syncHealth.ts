import type { AccountSyncStatus } from '../api/client'

export type SyncHealthMessage =
  | { kind: 'ok'; text: string }
  | { kind: 'warning'; entries: { accountId: number; text: string; link: '/import' | '/subscription' }[] }

function utcDate(value: string): Date {
  return new Date(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value) ? value : `${value}Z`)
}

export function syncHealthMessage(accounts: AccountSyncStatus[]): SyncHealthMessage | null {
  if (!accounts.length) return null
  const affected = accounts.filter(account => account.health !== 'ok')
  if (!affected.length) {
    const oldest = Math.min(...accounts.map(account => utcDate(account.last_success_at!).getTime()))
    const time = new Date(oldest).toLocaleTimeString('pl-PL', { hour: '2-digit', minute: '2-digit' })
    return { kind: 'ok', text: `Dane aktualne – ostatnia synchronizacja ${time}` }
  }
  return {
    kind: 'warning',
    entries: affected.map(account => {
      if (account.health === 'paused') return { accountId: account.account_id, text: `Import wstrzymany – ${account.account_name}`, link: '/subscription' }
      let detail = 'jeszcze nie zsynchronizowano'
      if (account.health === 'error') detail = `błąd synchronizacji: ${(account.last_error ?? '').slice(0, 120)}`
      if (account.health === 'stale' && account.last_success_at) {
        detail = `ostatnia udana synchronizacja ${utcDate(account.last_success_at).toLocaleString('pl-PL', { dateStyle: 'short', timeStyle: 'short' })}`
      }
      return { accountId: account.account_id, text: `Dane mogą być niepełne: ${account.account_name} – ${detail}`, link: '/import' }
    }),
  }
}
