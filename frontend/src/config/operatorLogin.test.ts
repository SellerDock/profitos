import { describe, expect, it } from 'vitest'
import { normalizeOperatorLoginPath } from './operatorLogin'

describe('normalizeOperatorLoginPath', () => {
  it.each([undefined, '', '/', '///', '/login', 'login/', '/register/', 'admin', 'bad path', '/login?next=admin', '/x#y', '/ą'])('uses the default for invalid or reserved value %s', raw => {
    expect(normalizeOperatorLoginPath(raw)).toBe('/operator-login')
  })

  it.each([
    ['secret_123', '/secret_123'],
    ['/secret-123/', '/secret-123'],
    ['team/operator///', '/team/operator'],
  ])('normalizes %s to %s', (raw, expected) => {
    expect(normalizeOperatorLoginPath(raw)).toBe(expected)
  })
})
