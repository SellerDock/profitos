const DEFAULT_OPERATOR_LOGIN_PATH = '/operator-login'
const RESERVED_PATHS = new Set(['/', '/login', '/register', '/admin'])

export function normalizeOperatorLoginPath(raw: string | undefined): string {
  if (!raw || !/^[A-Za-z0-9_\-/]+$/.test(raw)) return DEFAULT_OPERATOR_LOGIN_PATH

  const path = `/${raw.replace(/^\//, '')}`.replace(/\/+$/, '') || '/'
  return RESERVED_PATHS.has(path) ? DEFAULT_OPERATOR_LOGIN_PATH : path
}

export const OPERATOR_LOGIN_PATH = normalizeOperatorLoginPath(import.meta.env.VITE_OPERATOR_LOGIN_PATH)
