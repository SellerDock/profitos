import type { OrderLineItem, RecentOrder } from '../api/client'

export function orderRefundProfit(profit: number | null, refund: RecentOrder['refund'], items: OrderLineItem[], showNet: boolean): number | null {
  if (profit == null || !refund) return profit
  let recoveredCost = 0
  for (const item of items) {
    const units = refund.kind === 'cancel' ? item.quantity : refund.kind === 'return' ? item.returned_units : item.refunded_units
    if (units > 0) {
      if (item.cogs == null || !item.quantity) return null
      recoveredCost += Number(item.cogs) * units / item.quantity
    }
  }
  const goods = Number(showNet ? refund.goods_net : refund.goods_gross)
  const delivery = Number(refund.delivery_gross) / (showNet ? 1.23 : 1)
  return profit - goods - delivery + recoveredCost
}
