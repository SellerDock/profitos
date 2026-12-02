import { describe, expect, it } from 'vitest'
import type { DashboardProductRow, PnLSummary } from '../api/client'
import { calculateUnallocatedCosts } from './unallocatedCosts'

const summary = (values: Partial<PnLSummary> = {}) => ({
  total_allegro_net: '100', total_allegro: '123', price_adjust_cost: '0',
  campaign_bonus: '0', refund_commission: '0', commission_refunds_amount: '0', ...values,
} as PnLSummary)
const row = (values: Partial<DashboardProductRow> = {}) => ({ ...summary(), ...values } as DashboardProductRow)

describe('calculateUnallocatedCosts', () => {
  it('odejmuje koszt bez wierszy produktów', () => {
    expect(calculateUnallocatedCosts(summary(), [], true, '').unallocatedProfitImpact).toBe(-100)
  })
  it('nie zmienia zysku, gdy wiersze pokrywają podsumowanie', () => {
    expect(calculateUnallocatedCosts(summary(), [row()], true, '').unallocatedProfitImpact).toBe(0)
  })
  it('dodaje nieprzypisaną dodatnią korektę', () => {
    expect(calculateUnallocatedCosts(summary({ total_allegro_net: '0', campaign_bonus: '12.30' }), [], true, '').unallocatedProfitImpact).toBeCloseTo(10)
  })
  it('używa kwot brutto w trybie brutto', () => {
    expect(calculateUnallocatedCosts(summary(), [], false, '').unallocatedProfitImpact).toBe(-123)
  })
  it('pomija uzgodnienie przy wyszukiwaniu', () => {
    expect(calculateUnallocatedCosts(summary(), [], true, 'produkt').unallocatedProfitImpact).toBe(0)
  })
})
