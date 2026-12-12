import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router'
import { ScopeSelector } from './ScopeSelector'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: 'en', changeLanguage: vi.fn() },
  }),
}))

// Unsorted, with the same namespace on two clusters and a duplicate row.
const NAMESPACES = [
  { namespace: 'payments', cluster_name: 'cluster-b' },
  { namespace: 'grafana', cluster_name: 'cluster-a' },
  { namespace: 'payments', cluster_name: 'cluster-a' },
  { namespace: 'payments', cluster_name: 'cluster-a' },
  { namespace: 'billing', cluster_name: 'cluster-b' },
]

vi.mock('../../api/namespaces', () => ({
  useNamespaces: () => ({ data: NAMESPACES }),
}))

vi.mock('../../api/settings', () => ({
  useThresholds: () => ({ data: undefined }),
}))

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({ isSecTeam: false }),
}))

function LocationProbe() {
  const location = useLocation()
  return <span data-testid="search">{location.search}</span>
}

function renderSelector(initialEntry: string) {
  render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <ScopeSelector />
      <LocationProbe />
    </MemoryRouter>,
  )
}

function currentSearch() {
  return screen.getByTestId('search').textContent
}

async function openMenu(labelKey: 'scope.clusterLabel' | 'scope.namespaceLabel', placeholderKey: string) {
  fireEvent.click(screen.getByRole('button', { name: new RegExp(`^${labelKey}: `) }))
  const search = screen.getByRole('textbox', { name: placeholderKey }) as HTMLInputElement
  await waitFor(() => expect(document.activeElement).toBe(search))
  return search
}

function optionNames() {
  return screen.queryAllByRole('option').map(option => option.textContent)
}

let fetchSpy: ReturnType<typeof vi.spyOn>

beforeEach(() => {
  fetchSpy = vi.spyOn(globalThis, 'fetch')
})

afterEach(() => {
  fetchSpy.mockRestore()
})

describe('ScopeSelector', () => {
  it('lists clusters and namespaces sorted and deduplicated', async () => {
    renderSelector('/cves')
    await openMenu('scope.clusterLabel', 'scope.searchClusters')
    expect(optionNames()).toEqual(['scope.allClusters', 'cluster-a', 'cluster-b'])
    fireEvent.keyDown(document.activeElement as Element, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('textbox')).not.toBeInTheDocument())

    await openMenu('scope.namespaceLabel', 'scope.searchNamespaces')
    expect(optionNames()).toEqual(['scope.allNamespaces', 'billing', 'grafana', 'payments'])
  })

  it('limits namespaces to the selected cluster', async () => {
    renderSelector('/cves?cluster=cluster-b')
    await openMenu('scope.namespaceLabel', 'scope.searchNamespaces')
    expect(optionNames()).toEqual(['scope.allNamespaces', 'billing', 'payments'])
  })

  it('typing changes neither the URL nor triggers requests', async () => {
    renderSelector('/cves?ns=payments&ignore_thresholds=1')
    const before = currentSearch()
    const search = await openMenu('scope.namespaceLabel', 'scope.searchNamespaces')
    fireEvent.change(search, { target: { value: 'gra' } })
    fireEvent.change(search, { target: { value: 'graf' } })
    expect(currentSearch()).toBe(before)
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  it('keeps a namespace that exists on the newly selected cluster and other URL params', async () => {
    renderSelector('/cves?ns=payments&ignore_thresholds=1&sort=epss')
    const search = await openMenu('scope.clusterLabel', 'scope.searchClusters')
    fireEvent.change(search, { target: { value: 'B' } })
    fireEvent.click(screen.getByRole('option', { name: 'cluster-b' }))

    const params = new URLSearchParams(currentSearch() ?? '')
    expect(params.get('cluster')).toBe('cluster-b')
    expect(params.get('ns')).toBe('payments')
    expect(params.get('ignore_thresholds')).toBe('1')
    expect(params.get('sort')).toBe('epss')
  })

  it('drops a namespace that does not exist on the newly selected cluster', async () => {
    renderSelector('/cves?ns=grafana&ignore_thresholds=1')
    await openMenu('scope.clusterLabel', 'scope.searchClusters')
    fireEvent.click(screen.getByRole('option', { name: 'cluster-b' }))

    const params = new URLSearchParams(currentSearch() ?? '')
    expect(params.get('cluster')).toBe('cluster-b')
    expect(params.has('ns')).toBe(false)
    expect(params.get('ignore_thresholds')).toBe('1')
  })

  it('"all namespaces" removes only the namespace from the URL', async () => {
    renderSelector('/cves?cluster=cluster-a&ns=payments&ignore_thresholds=1')
    await openMenu('scope.namespaceLabel', 'scope.searchNamespaces')
    fireEvent.click(screen.getByRole('option', { name: 'scope.allNamespaces' }))

    const params = new URLSearchParams(currentSearch() ?? '')
    expect(params.get('cluster')).toBe('cluster-a')
    expect(params.has('ns')).toBe(false)
    expect(params.get('ignore_thresholds')).toBe('1')
  })
})
