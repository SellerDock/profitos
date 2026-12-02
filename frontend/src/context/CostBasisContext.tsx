import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'

export type CostBasis = 'historical' | 'current'

const STORAGE_KEY = 'profitos.costBasis'

type CostBasisContextValue = {
  basis: CostBasis
  isHistorical: boolean
  setBasis: (basis: CostBasis) => void
  toggleBasis: () => void
}

const CostBasisContext = createContext<CostBasisContextValue | null>(null)

function readInitialBasis(): CostBasis {
  if (typeof window === 'undefined') return 'historical'
  const stored = window.localStorage.getItem(STORAGE_KEY)
  return stored === 'current' || stored === 'historical' ? stored : 'historical'
}

export function CostBasisProvider({ children }: { children: ReactNode }) {
  const [basis, setBasisState] = useState<CostBasis>(readInitialBasis)

  useEffect(() => {
    window.localStorage.setItem(STORAGE_KEY, basis)
  }, [basis])

  const setBasis = useCallback((nextBasis: CostBasis) => {
    setBasisState(nextBasis)
  }, [])

  const toggleBasis = useCallback(() => {
    setBasisState(current => current === 'historical' ? 'current' : 'historical')
  }, [])

  const value = useMemo(() => ({
    basis,
    isHistorical: basis === 'historical',
    setBasis,
    toggleBasis,
  }), [basis, setBasis, toggleBasis])

  return (
    <CostBasisContext.Provider value={value}>
      {children}
    </CostBasisContext.Provider>
  )
}

export function useCostBasis() {
  const context = useContext(CostBasisContext)
  if (!context) throw new Error('useCostBasis must be used inside CostBasisProvider')
  return context
}
