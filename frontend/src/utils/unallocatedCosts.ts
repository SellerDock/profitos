import type { DashboardProductRow, PnLSummary } from '../api/client'
import { allegroAdjustmentForMode, allegroCostForMode } from './allegroCostMode'

type Components = Pick<PnLSummary, 'total_allegro_net' | 'total_allegro' | 'price_adjust_cost' | 'campaign_bonus' | 'refund_commission' | 'commission_refunds_amount' | 'delivery_result' | 'delivery_result_net'>

export function calculateUnallocatedCosts(summary: Components, rows: DashboardProductRow[], isVatPayer: boolean, search: string) {
  const difference = (value: (item: Components) => number) =>
    search ? 0 : value(summary) - rows.reduce((sum, row) => sum + value(row), 0)
  const breakdown = {
    totalAllegro: difference(item => allegroCostForMode(item.total_allegro_net, item.total_allegro, isVatPayer)),
    priceAdjust: difference(item => allegroAdjustmentForMode(item.price_adjust_cost, isVatPayer)),
    campaignBonus: difference(item => allegroAdjustmentForMode(item.campaign_bonus, isVatPayer)),
    refundCommission: difference(item => allegroAdjustmentForMode(item.refund_commission, isVatPayer)),
    deliveryResult: search ? 0 : Number((isVatPayer ? summary.delivery_result_net : summary.delivery_result) ?? 0),
    commissionRefunds: difference(item => allegroAdjustmentForMode(item.commission_refunds_amount, isVatPayer)),
  }
  return {
    unallocatedProfitImpact: -breakdown.totalAllegro + breakdown.priceAdjust + breakdown.campaignBonus + breakdown.refundCommission + breakdown.commissionRefunds + breakdown.deliveryResult,
    breakdown,
  }
}
