import { describe, it, expect, vi, beforeEach } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'

const mockGet = vi.fn()
vi.mock('./client', () => ({
  api: {
    get: (...args: unknown[]) => mockGet(...args),
    post: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
  },
}))

import { cveKeys, useCveDeployments, useCveDetail, useCves, useCveFixes, useCvesByImage } from './cves'
import { getErrorMessage } from '../utils/errors'

function wrapperFor(qc: QueryClient) {
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

beforeEach(() => {
  mockGet.mockReset()
  mockGet.mockResolvedValue({})
})

describe('CVE detail scope', () => {
  it('sends the sidebar scope with the detail request', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { result } = renderHook(
      () => useCveDetail('CVE-2024-1234', { cluster: 'cluster-a', namespace: 'payments', ignoreThresholds: true }),
      { wrapper: wrapperFor(qc) },
    )
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(mockGet).toHaveBeenCalledWith('/cves/CVE-2024-1234?cluster=cluster-a&namespace=payments', {
      signal: expect.any(AbortSignal),
    })
  })

  it('sends no query string without a scope', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { result } = renderHook(() => useCveDetail('CVE-2024-1234'), { wrapper: wrapperFor(qc) })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(mockGet).toHaveBeenCalledWith('/cves/CVE-2024-1234', { signal: expect.any(AbortSignal) })
  })

  it('scopes the deployments request', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { result } = renderHook(() => useCveDeployments('CVE-2024-1234', { namespace: 'payments' }), {
      wrapper: wrapperFor(qc),
    })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(mockGet).toHaveBeenCalledWith('/cves/CVE-2024-1234/deployments?namespace=payments', {
      signal: expect.any(AbortSignal),
    })
  })

  it('caches each scope separately while the id prefix still matches all of them', () => {
    const scoped = cveKeys.detail('CVE-2024-1234', { namespace: 'payments' })
    const unscoped = cveKeys.detail('CVE-2024-1234')
    expect(scoped).not.toEqual(unscoped)
    expect(scoped.slice(0, 3)).toEqual(['cves', 'detail', 'CVE-2024-1234'])
    expect(unscoped.slice(0, 3)).toEqual(['cves', 'detail', 'CVE-2024-1234'])
  })

  it('drops the previous detail and passes the backend message on when the new scope has no match', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const scopeMessage = 'This CVE was not found in the selected scope.'
    mockGet.mockImplementation((path: string) =>
      path.includes('namespace=') ? Promise.reject(new Error(scopeMessage)) : Promise.resolve({ cve_id: 'CVE-2024-1234' }),
    )
    const { result, rerender } = renderHook(
      ({ scope }: { scope: { namespace?: string } }) => useCveDetail('CVE-2024-1234', scope),
      { wrapper: wrapperFor(qc), initialProps: { scope: {} } },
    )
    await waitFor(() => expect(result.current.data).toEqual({ cve_id: 'CVE-2024-1234' }))

    rerender({ scope: { namespace: 'payments' } })
    // No stale detail of the previous scope while the new one loads.
    expect(result.current.data).toBeUndefined()

    await waitFor(() => expect(result.current.isError).toBe(true))
    expect(result.current.data).toBeUndefined()
    expect(getErrorMessage(result.current.error)).toBe(scopeMessage)
  })
})

describe('CVE list requests', () => {
  it('retains rows across pages but never across cluster, namespace or threshold changes', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const initialProps = { cluster: 'east', namespace: 'one', ignoreThresholds: true, page: 1 }
    const { result, rerender } = renderHook(({ page, ...scope }: typeof initialProps) => [
      useCves({ page }, scope).data,
      useCvesByImage(scope).data,
      useCveFixes({ page }, scope).data,
    ], { wrapper: wrapperFor(qc), initialProps })
    await waitFor(() => expect(result.current).toEqual([{}, {}, {}]))
    mockGet.mockImplementation(() => new Promise(() => {}))
    rerender({ ...initialProps, page: 2 })
    expect(result.current).toEqual([{}, {}, {}])
    for (const change of [{ cluster: 'west' }, { namespace: 'two' }, { ignoreThresholds: false }]) {
      rerender({ ...initialProps, ...change })
      expect(result.current).toEqual([undefined, undefined, undefined])
    }
  })

  it('sends nothing while the list view is hidden', () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { result } = renderHook(() => useCves({ page: 1 }, {}, false), { wrapper: wrapperFor(qc) })
    expect(result.current.fetchStatus).toBe('idle')
    expect(mockGet).not.toHaveBeenCalled()
  })

  it('aborts the superseded request when the filters change', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const signals: AbortSignal[] = []
    mockGet.mockImplementation((_path: string, init: { signal: AbortSignal }) => {
      signals.push(init.signal)
      return new Promise(() => {})
    })
    const { rerender } = renderHook(({ page }: { page: number }) => useCves({ page }), {
      wrapper: wrapperFor(qc),
      initialProps: { page: 1 },
    })
    await waitFor(() => expect(signals).toHaveLength(1))

    rerender({ page: 2 })

    await waitFor(() => expect(signals).toHaveLength(2))
    await waitFor(() => expect(signals[0].aborted).toBe(true))
    expect(signals[1].aborted).toBe(false)
  })
})
