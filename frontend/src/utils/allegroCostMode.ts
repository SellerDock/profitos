import { grossToNet23, num, type MoneyInput } from './money'

export function allegroCostForMode(net: MoneyInput, gross: MoneyInput, isVatPayer: boolean): number {
  if (isVatPayer) return num(net)
  // Older API responses may omit gross; reconstruct it using the 23% VAT rate.
  return gross == null ? num(net) * 1.23 : num(gross)
}

export function allegroAdjustmentForMode(grossAdjustment: MoneyInput, isVatPayer: boolean): number {
  return isVatPayer ? grossToNet23(grossAdjustment) : num(grossAdjustment)
}
