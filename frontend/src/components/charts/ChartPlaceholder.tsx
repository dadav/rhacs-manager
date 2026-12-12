import type { ReactNode } from 'react'

// Centered subtle message that takes the place of a chart plot at its height
// (no data, or every series hidden).
export function ChartPlaceholder({ height, children }: { height: number; children: ReactNode }) {
  return (
    <div style={{ height, display: 'flex', alignItems: 'center', justifyContent: 'center', textAlign: 'center', color: 'var(--pf-t--global--text--color--subtle)', fontSize: 13 }}>
      {children}
    </div>
  )
}
