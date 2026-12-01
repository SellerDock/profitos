import { describe, expect, it } from 'vitest'
import { computeFinancials } from '../crypto/financialVault'
import { allegroAdjustmentForMode, allegroCostForMode } from './allegroCostMode'

describe('Allegro costs by display mode', () => {
  it('selects net or gross costs, with a fallback for missing gross', () => {
    expect(allegroCostForMode('10', '12.3', true)).toBe(10)
    expect(allegroCostForMode('10', '12.3', false)).toBe(12.3)
    expect(allegroCostForMode('10', undefined, false)).toBeCloseTo(12.3)
    expect(allegroCostForMode('10', null, false)).toBeCloseTo(12.3)
    expect(allegroCostForMode('10', '0', false)).toBe(0)
  })

  it('selects adjustments in the matching mode', () => {
    expect(allegroAdjustmentForMode('12.3', true)).toBeCloseTo(10)
    expect(allegroAdjustmentForMode('12.3', false)).toBe(12.3)
  })

  it('calculates gross profit with gross Allegro costs', () => {
    const result = computeFinancials({
      revenue: 123,
      units: 1,
      unitCost: 73.8,
      totalAllegro: allegroCostForMode('10', '12.3', false),
    })
    expect(result.profit).toBeCloseTo(36.9)
  })
})
