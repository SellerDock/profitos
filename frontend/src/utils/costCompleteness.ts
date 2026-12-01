export function summarizeOrderCosts(items: { cogs: number | null; isUnmapped: boolean }[]) {
  return items.reduce((summary, item) => ({
    cogs: summary.cogs + (item.cogs ?? 0),
    missingCostItems: summary.missingCostItems + (item.cogs == null || item.isUnmapped ? 1 : 0),
  }), { cogs: 0, missingCostItems: 0 })
}

export function summarizeProductRows(rows: { revenue: number; cogs: number | null; profit: number | null }[]) {
  const summary = rows.reduce((acc, row) => {
    acc.revenueTotal += row.revenue
    if (row.profit == null) {
      acc.missingCostRows += 1
    } else {
      acc.cogs += row.cogs ?? 0
      acc.profit += row.profit
      acc.revenueComplete += row.revenue
    }
    return acc
  }, { cogs: 0, profit: 0, revenueComplete: 0, revenueTotal: 0, missingCostRows: 0 })
  return { ...summary, marginPct: summary.revenueComplete > 0 ? summary.profit / summary.revenueComplete * 100 : null }
}
