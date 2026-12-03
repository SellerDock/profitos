import { describe, expect, it } from 'vitest'
import { orderRefundProfit } from './orderRefund'
import type { OrderLineItem, RecentOrder } from '../api/client'

const item = { quantity: 2, cogs: '80', returned_units: 1, refunded_units: 1 } as OrderLineItem
const refund = { kind: 'return', total_gross: '133', goods_gross: '123', goods_net: '100', delivery_gross: '10', refunded_at: null } as NonNullable<RecentOrder['refund']>
describe('orderRefundProfit', () => {
  it('rozlicza zwrot towaru netto i brutto', () => {
    expect(orderRefundProfit(200, refund, [item], true)).toBeCloseTo(200 - 100 - 10 / 1.23 + 40)
    expect(orderRefundProfit(200, refund, [item], false)).toBe(107)
  })
  it('przywraca cały koszt anulowanego zamówienia', () => {
    expect(orderRefundProfit(200, { ...refund, kind: 'cancel' }, [item], false)).toBe(147)
  })
  it('przywraca koszt jednostek objętych częściowym refundem', () => {
    expect(orderRefundProfit(200, { ...refund, kind: 'partial' }, [item], false)).toBe(107)
  })
  it('zachowuje brak wyniku, gdy koszt jest nieznany', () => {
    expect(orderRefundProfit(null, refund, [item], true)).toBeNull()
    expect(orderRefundProfit(200, refund, [{ ...item, cogs: null }], true)).toBeNull()
  })
})
