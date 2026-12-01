import { describe, expect, it } from 'vitest'
import { summarizeOrderCosts, summarizeProductRows } from './costCompleteness'

describe('summarizeOrderCosts', () => {
  it('counts missing costs and sums known costs', () => {
    expect(summarizeOrderCosts([{ cogs: 40, isUnmapped: false }, { cogs: null, isUnmapped: true }]))
      .toEqual({ cogs: 40, missingCostItems: 1 })
    expect(summarizeOrderCosts([{ cogs: 40, isUnmapped: false }, { cogs: 20, isUnmapped: false }]))
      .toEqual({ cogs: 60, missingCostItems: 0 })
  })
})

describe('summarizeProductRows', () => {
  it('calculates margin using only complete revenue', () => {
    expect(summarizeProductRows([{ revenue: 100, cogs: 60, profit: 30 }, { revenue: 100, cogs: null, profit: null }]))
      .toEqual({ cogs: 60, profit: 30, revenueComplete: 100, revenueTotal: 200, missingCostRows: 1, marginPct: 30 })
  })
  it('uses total revenue when all rows are complete', () => {
    expect(summarizeProductRows([{ revenue: 100, cogs: 60, profit: 30 }, { revenue: 100, cogs: 70, profit: 20 }]).marginPct).toBe(25)
  })
  it('returns no margin when all costs are missing', () => {
    const result = summarizeProductRows([{ revenue: 100, cogs: null, profit: null }])
    expect(result.profit).toBe(0)
    expect(result.marginPct).toBeNull()
  })
})
