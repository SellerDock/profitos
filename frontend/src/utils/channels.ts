import type { Account, EmpikConnectPayload, SalesChannel, ShopifyConnectPayload } from '../api/client'

const CHANNEL_LABELS: Record<SalesChannel, string> = { allegro: 'Allegro', empik: 'Empik', shopify: 'Shopify' }

export function channelLabel(channel: SalesChannel | undefined): string {
  return CHANNEL_LABELS[channel ?? 'allegro'] ?? String(channel)
}

export function isAllegroAccount(account: Pick<Account, 'channel'>): boolean {
  return (account.channel ?? 'allegro') === 'allegro'
}

/** Allegro Ads statistics can only be imported into Allegro accounts. */
export function adsImportableAccounts(accounts: Account[]): Account[] {
  return accounts.filter(account => isAllegroAccount(account)
    && (account.is_connected || account.token_expires_at || account.allegro_client_id !== 'dummy_id'))
}

/** Server `detail` (string, or a FastAPI validation list) with a fallback message. */
export function apiErrorMessage(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail
  if (typeof detail === 'string' && detail) return detail
  if (Array.isArray(detail)) {
    // Only `msg` is read: validation entries may echo the submitted input, including secrets.
    const messages = detail.map(item => (item as { msg?: unknown })?.msg).filter((msg): msg is string => typeof msg === 'string')
    if (messages.length) return messages.join('; ')
  }
  return fallback
}

export type ShopifyCredentialMode = 'client' | 'token'

export interface ShopifyFormValues {
  shop: string; mode: ShopifyCredentialMode; clientId: string; clientSecret: string; accessToken: string; name: string
}

/** Returns null while required fields are missing. */
export function buildEmpikPayload(values: { apiKey: string; name: string }, accountId?: number): EmpikConnectPayload | null {
  const api_key = values.apiKey.trim()
  if (!api_key) return null
  const name = values.name.trim()
  return { api_key, ...(name && { name }), ...(accountId !== undefined && { account_id: accountId }) }
}

/** Sends only the fields of the selected credential mode; null while required fields are missing. */
export function buildShopifyPayload(values: ShopifyFormValues, accountId?: number): ShopifyConnectPayload | null {
  const shop = values.shop.trim()
  const name = values.name.trim()
  const clientId = values.clientId.trim()
  const clientSecret = values.clientSecret.trim()
  const accessToken = values.accessToken.trim()
  const credentials = values.mode === 'client'
    ? clientId && clientSecret ? { client_id: clientId, client_secret: clientSecret } : null
    : accessToken ? { access_token: accessToken } : null
  if (!shop || !credentials) return null
  return { shop, ...credentials, ...(name && { name }), ...(accountId !== undefined && { account_id: accountId }) }
}
