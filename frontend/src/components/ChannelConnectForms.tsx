import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, CheckCircle2, Link2, RefreshCw } from 'lucide-react'
import { channelsApi, importApi, type Account, type ChannelConnectResult } from '../api/client'
import { apiErrorMessage, buildEmpikPayload, buildShopifyPayload, type ShopifyCredentialMode } from '../utils/channels'

interface FormProps {
  /** Set when replacing the key of an existing account. */
  account?: Account
  onCancelEdit: () => void
}

export function EmpikConnectForm({ account, onCancelEdit }: FormProps) {
  const [apiKey, setApiKey] = useState('')
  const [name, setName] = useState(account?.name ?? '')
  const connect = useConnect(channelsApi.connectEmpik, () => setApiKey(''))
  const payload = buildEmpikPayload({ apiKey, name }, account?.id)

  return (
    <ConnectPanel title="Empik" account={account} onCancelEdit={onCancelEdit}>
      <ol className="mb-4 list-decimal space-y-1 pl-5 text-sm leading-6 text-slate-600">
        <li>Zaloguj się do panelu sprzedawcy Empik.</li>
        <li>Otwórz ustawienia swojego użytkownika (Moje konto) → Klucz API.</li>
        <li>Wygeneruj klucz i wklej go poniżej.</li>
      </ol>
      <form
        className="space-y-3"
        onSubmit={event => {
          event.preventDefault()
          if (payload) connect.run(payload)
        }}
      >
        <SecretField label="Klucz API" value={apiKey} onChange={setApiKey} />
        <TextField label="Nazwa konta (opcjonalnie)" value={name} onChange={setName} placeholder="Domyślnie nazwa sklepu" />
        <SubmitButton disabled={!payload || connect.isPending} pending={connect.isPending} edit={!!account} label="Połącz Empik" />
      </form>
      <ConnectFeedback error={connect.error} result={connect.result} />
    </ConnectPanel>
  )
}

export function ShopifyConnectForm({ account, onCancelEdit }: FormProps) {
  const [shop, setShop] = useState(account?.external_account_id ?? '')
  const [mode, setMode] = useState<ShopifyCredentialMode>('client')
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [accessToken, setAccessToken] = useState('')
  const [name, setName] = useState(account?.name ?? '')
  const clearSecrets = () => {
    setClientId('')
    setClientSecret('')
    setAccessToken('')
  }
  const connect = useConnect(channelsApi.connectShopify, clearSecrets)
  const payload = buildShopifyPayload({ shop, mode, clientId, clientSecret, accessToken, name }, account?.id)

  return (
    <ConnectPanel title="Shopify" account={account} onCancelEdit={onCancelEdit}>
      {mode === 'client' ? (
        <ol className="mb-4 list-decimal space-y-1 pl-5 text-sm leading-6 text-slate-600">
          <li>W Shopify Dev Dashboard utwórz aplikację.</li>
          <li>Nadaj uprawnienia <Scopes />.</li>
          <li>Zainstaluj aplikację w sklepie i skopiuj Client ID oraz Secret.</li>
        </ol>
      ) : (
        <p className="mb-4 text-sm leading-6 text-slate-600">
          Dla istniejącej aplikacji niestandardowej: skopiuj jej token Admin API (zaczyna się od shpat_).
          Aplikacja potrzebuje uprawnień <Scopes />.
        </p>
      )}
      <form
        className="space-y-3"
        onSubmit={event => {
          event.preventDefault()
          if (payload) connect.run(payload)
        }}
      >
        <TextField label="Adres sklepu" value={shop} onChange={setShop} placeholder="twoj-sklep.myshopify.com" />
        <fieldset>
          <legend className="mb-1 text-xs font-medium text-slate-500">Sposób połączenia</legend>
          <div className="space-y-1">
            {([
              ['client', 'Aplikacja z Dev Dashboard (Client ID i Secret)'],
              ['token', 'Token dostępu Admin API'],
            ] as const).map(([value, label]) => (
              <label key={value} className="flex cursor-pointer items-start gap-2 text-sm text-slate-700">
                <input
                  type="radio"
                  name="shopify-credential-mode"
                  className="mt-0.5"
                  checked={mode === value}
                  onChange={() => {
                    setMode(value)
                    clearSecrets()
                  }}
                />
                {label}
              </label>
            ))}
          </div>
        </fieldset>
        {mode === 'client' ? (
          <>
            <SecretField label="Client ID" value={clientId} onChange={setClientId} />
            <SecretField label="Client Secret" value={clientSecret} onChange={setClientSecret} />
          </>
        ) : (
          <SecretField label="Token dostępu Admin API" value={accessToken} onChange={setAccessToken} />
        )}
        <TextField label="Nazwa konta (opcjonalnie)" value={name} onChange={setName} placeholder="Domyślnie nazwa sklepu" />
        <SubmitButton disabled={!payload || connect.isPending} pending={connect.isPending} edit={!!account} label="Połącz Shopify" />
      </form>
      <ConnectFeedback error={connect.error} result={connect.result} />
    </ConnectPanel>
  )
}

function Scopes() {
  return <span className="break-words font-mono text-xs">read_orders, read_all_orders, read_products</span>
}

function useConnect<T>(connectFn: (payload: T) => Promise<ChannelConnectResult>, clearSecrets: () => void) {
  const queryClient = useQueryClient()
  const [result, setResult] = useState<ChannelConnectResult | null>(null)
  const mutation = useMutation({
    mutationFn: connectFn,
    gcTime: 0, // do not keep submitted secrets in the mutation cache
    onMutate: () => setResult(null),
    onSuccess: data => {
      setResult(data)
      clearSecrets()
      queryClient.invalidateQueries({ queryKey: ['accounts'] })
      queryClient.invalidateQueries({ queryKey: ['import-status'] })
    },
  })
  return { run: mutation.mutate, isPending: mutation.isPending, error: mutation.error, result }
}

function ConnectPanel({ title, account, onCancelEdit, children }: FormProps & { title: string; children: ReactNode }) {
  const ref = useRef<HTMLElement>(null)
  const editing = !!account
  useEffect(() => {
    if (editing) ref.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [editing])

  return (
    <section ref={ref} className="apos-panel min-w-0 p-5" aria-label={`Połączenie z ${title}`}>
      <h3 className="mb-3 flex items-center gap-2 font-semibold text-slate-950">
        <Link2 size={16} aria-hidden="true" /> {account ? `Zmień klucz ${title}` : `Dodaj konto ${title}`}
      </h3>
      {account && (
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-700">
          <span className="min-w-0 break-words">Konto: {account.name}</span>
          <button type="button" onClick={onCancelEdit} className="text-xs font-medium underline">Anuluj</button>
        </div>
      )}
      {children}
    </section>
  )
}

function SecretField({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-medium text-slate-500">{label}</span>
      <input
        type="password"
        autoComplete="off"
        spellCheck={false}
        value={value}
        onChange={event => onChange(event.target.value)}
        className="apos-control w-full"
      />
    </label>
  )
}

function TextField({ label, value, onChange, placeholder }: { label: string; value: string; onChange: (value: string) => void; placeholder?: string }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-medium text-slate-500">{label}</span>
      <input
        autoComplete="off"
        autoCapitalize="off"
        spellCheck={false}
        value={value}
        onChange={event => onChange(event.target.value)}
        placeholder={placeholder}
        className="apos-control w-full"
      />
    </label>
  )
}

function SubmitButton({ disabled, pending, edit, label }: { disabled: boolean; pending: boolean; edit: boolean; label: string }) {
  return (
    <button type="submit" disabled={disabled} className="apos-button-primary w-full">
      {pending ? 'Sprawdzam klucz…' : edit ? 'Zapisz nowy klucz' : label}
    </button>
  )
}

function ConnectFeedback({ error, result }: { error: unknown; result: ChannelConnectResult | null }) {
  if (error) {
    return (
      <p role="alert" className="mt-3 flex items-start gap-2 text-sm text-red-700">
        <AlertCircle size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
        <span className="min-w-0 break-words">{apiErrorMessage(error, 'Nie udało się połączyć konta.')}</span>
      </p>
    )
  }
  return result ? <ConnectSuccess key={result.account.id} result={result} /> : null
}

function ConnectSuccess({ result }: { result: ChannelConnectResult }) {
  const queryClient = useQueryClient()
  const sync = useMutation({
    mutationFn: () => importApi.sync(result.account.id, 90),
    onSuccess: () => queryClient.invalidateQueries(),
  })

  return (
    <div className="mt-4 space-y-3">
      <p role="status" className="flex items-start gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
        <CheckCircle2 size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
        <span className="min-w-0 break-words">Połączono konto {result.account.name}.</span>
      </p>
      {result.warnings.map(warning => (
        <p key={warning} className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900">{warning}</p>
      ))}
      <button type="button" onClick={() => sync.mutate()} disabled={sync.isPending} className="apos-button w-full">
        <RefreshCw size={14} className={sync.isPending ? 'animate-spin' : ''} aria-hidden="true" />
        {sync.isPending ? 'Pobieram dane…' : 'Pobierz dane (90 dni)'}
      </button>
      {sync.data && !sync.data.error && (
        <p role="status" className="text-sm text-emerald-700">
          Pobrano: zamówienia {sync.data.orders_count}, wpisy rozliczeń {sync.data.billing_count}, oferty {sync.data.offers_count}.
        </p>
      )}
      {(sync.isError || sync.data?.error) && (
        <p role="alert" className="break-words text-sm text-red-700">
          {sync.data?.error || apiErrorMessage(sync.error, 'Nie udało się pobrać danych.')}
        </p>
      )}
    </div>
  )
}
