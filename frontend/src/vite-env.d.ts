/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string
  readonly VITE_OPERATOR_LOGIN_PATH?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
