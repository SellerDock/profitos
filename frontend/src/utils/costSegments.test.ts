import { describe, expect, it } from 'vitest'
import type { CostSegment, EncryptedValue } from '../api/client'
import { unitCostFromSegments } from './costSegments'

const segment = (cost: string, units: string, source: CostSegment['source'] = 'history'): CostSegment => ({
  history_id: 1, valid_from: '2026-01-01', valid_to: null, source, share: '1', units,
  encrypted_cost: { ciphertext: cost, nonce: '', key_version: 1, aad_context: '' },
})
const decrypt = async (envelope: EncryptedValue) => envelope.ciphertext === 'missing' ? null : Number(envelope.ciphertext)

describe('unitCostFromSegments', () => {
  it('oblicza średnią ważoną jednostkami', async () => {
    expect(await unitCostFromSegments([segment('40', '1'), segment('60', '3')], decrypt)).toEqual({ unitCost: 55, beforeHistoryUnits: 0 })
  })
  it('sumuje jednostki sprzed historii', async () => {
    expect(await unitCostFromSegments([segment('40', '2', 'before_history')], decrypt)).toEqual({ unitCost: 40, beforeHistoryUnits: 2 })
  })
  it('zwraca brak kosztu, gdy segment z jednostkami nie może zostać odszyfrowany', async () => {
    expect((await unitCostFromSegments([segment('40', '1'), segment('missing', '2')], decrypt)).unitCost).toBeNull()
  })
  it('dla zerowej liczby jednostek używa pierwszego kosztu', async () => {
    expect((await unitCostFromSegments([segment('40', '0'), segment('60', '0')], decrypt)).unitCost).toBe(40)
  })
  it('dla pustej listy zwraca brak kosztu', async () => {
    expect(await unitCostFromSegments([], decrypt)).toEqual({ unitCost: null, beforeHistoryUnits: 0 })
  })
})
