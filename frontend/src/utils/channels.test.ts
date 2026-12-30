import { describe, expect, it } from 'vitest'
import type { Account } from '../api/client'
import { adsImportableAccounts, apiErrorMessage, buildEmpikPayload, buildShopifyPayload, channelLabel, type ShopifyFormValues } from './channels'

function account(overrides: Partial<Account> = {}): Account {
  return { id: 1, name: 'Konto', allegro_client_id: 'id', color: '#000000', created_at: '2026-01-01T00:00:00',
    token_expires_at: null, is_connected: true, channel: 'allegro', external_account_id: null, ...overrides }
}

const shopify: ShopifyFormValues = {
  shop: ' sklep ', mode: 'client', clientId: ' abc ', clientSecret: 'sec', accessToken: 'shpat_x', name: '',
}

describe('channels', () => {
  it('labels channels', () => {
    expect(channelLabel('empik')).toBe('Empik')
    expect(channelLabel('shopify')).toBe('Shopify')
    expect(channelLabel(undefined)).toBe('Allegro')
  })

  it('offers Ads import only for Allegro accounts', () => {
    const accounts = [
      account(),
      account({ id: 2, channel: 'empik', allegro_client_id: '' }),
      account({ id: 3, channel: 'shopify', allegro_client_id: '' }),
      account({ id: 4, is_connected: false, allegro_client_id: 'dummy_id' }),
    ]
    expect(adsImportableAccounts(accounts).map(item => item.id)).toEqual([1])
  })

  it('reads the server detail and never echoes validation input', () => {
    expect(apiErrorMessage({ response: { data: { detail: 'Zły klucz.' } } }, 'x')).toBe('Zły klucz.')
    expect(apiErrorMessage({ response: { data: { detail: [{ msg: 'Pole wymagane', input: 'sekret' }] } } }, 'x'))
      .toBe('Pole wymagane')
    expect(apiErrorMessage(new Error('Network Error'), 'Nie udało się.')).toBe('Nie udało się.')
  })

  it('builds the Empik payload', () => {
    expect(buildEmpikPayload({ apiKey: '  ', name: 'a' })).toBeNull()
    expect(buildEmpikPayload({ apiKey: ' key ', name: ' ' })).toEqual({ api_key: 'key' })
    expect(buildEmpikPayload({ apiKey: 'key', name: 'Mój' }, 7)).toEqual({ api_key: 'key', name: 'Mój', account_id: 7 })
  })

  it('sends exactly one Shopify credential mode', () => {
    expect(buildShopifyPayload(shopify)).toEqual({ shop: 'sklep', client_id: 'abc', client_secret: 'sec' })
    expect(buildShopifyPayload({ ...shopify, mode: 'token' }, 3))
      .toEqual({ shop: 'sklep', access_token: 'shpat_x', account_id: 3 })
    expect(buildShopifyPayload({ ...shopify, clientSecret: '' })).toBeNull()
    expect(buildShopifyPayload({ ...shopify, shop: '' })).toBeNull()
  })
})
