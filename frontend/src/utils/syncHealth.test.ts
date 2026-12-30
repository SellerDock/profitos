import { describe, expect, it } from 'vitest'
import type { AccountSyncStatus } from '../api/client'
import { syncHealthMessage } from './syncHealth'

function account(overrides: Partial<AccountSyncStatus> = {}): AccountSyncStatus {
  return { account_id: 1, account_name: 'Konto', color: '#000000', channel: 'allegro', is_connected: true, last_sync: null,
    last_success_at: '2026-01-01T10:00:00', last_error_at: null, last_error: null,
    health: 'ok', imports_paused: false, ...overrides }
}

describe('syncHealthMessage', () => {
  it('ignores empty accounts and uses the oldest success', () => {
    expect(syncHealthMessage([])).toBeNull()
    const earlier = '2026-01-01T09:00:00Z'
    const expected = new Date(earlier).toLocaleTimeString('pl-PL', { hour: '2-digit', minute: '2-digit' })
    expect(syncHealthMessage([account(), account({ account_id: 2, last_success_at: earlier })]))
      .toEqual({ kind: 'ok', text: `Dane aktualne – ostatnia synchronizacja ${expected}` })
  })
  it('reports all affected accounts and truncates errors', () => {
    const result = syncHealthMessage([
      account({ health: 'stale' }),
      account({ account_id: 2, health: 'error', last_error: 'x'.repeat(140) }),
      account({ account_id: 3, health: 'never', last_success_at: null }),
      account({ account_id: 4, health: 'paused', imports_paused: true }),
    ])
    expect(result?.kind).toBe('warning')
    if (result?.kind !== 'warning') throw new Error('Expected warning')
    expect(result.entries[0].text).toContain('ostatnia udana synchronizacja')
    expect(result.entries[1].text).toContain('x'.repeat(120))
    expect(result.entries[1].text).not.toContain('x'.repeat(121))
    expect(result.entries[2].text).toContain('jeszcze nie zsynchronizowano')
    expect(result.entries[3]).toMatchObject({ text: 'Import wstrzymany – Konto', link: '/subscription' })
  })
})
