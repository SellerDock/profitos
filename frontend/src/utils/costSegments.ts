import type { CostSegment, EncryptedValue } from '../api/client'

export async function unitCostFromSegments(
  segments: CostSegment[],
  decrypt: (envelope: EncryptedValue) => Promise<number | null>,
): Promise<{ unitCost: number | null; beforeHistoryUnits: number }> {
  let totalUnits = 0
  let weightedCost = 0
  let beforeHistoryUnits = 0
  let missingCost = false
  for (const segment of segments) {
    const units = Number(segment.units)
    if (segment.source === 'before_history') beforeHistoryUnits += units
    if (units > 0) {
      totalUnits += units
      const cost = await decrypt(segment.encrypted_cost)
      if (cost == null) missingCost = true
      else weightedCost += cost * units
    }
  }
  const unitCost = totalUnits > 0
    ? (missingCost ? null : weightedCost / totalUnits)
    : segments.length ? await decrypt(segments[0].encrypted_cost) : null
  return { unitCost, beforeHistoryUnits }
}
