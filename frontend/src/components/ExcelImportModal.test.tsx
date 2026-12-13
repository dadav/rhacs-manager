import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ExcelImportModal } from './ExcelImportModal'
import { importExcel, type ImportConfirmResult, type ImportPreviewResult } from '../api/exports'
import i18n from '../i18n'

vi.mock('../api/exports', () => ({ importExcel: vi.fn() }))

function deferred<Result = ImportPreviewResult>() {
  let resolve!: (value: Result) => void
  let reject!: (error: Error) => void
  const promise = new Promise<Result>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

function preview(cve: string): ImportPreviewResult {
  return { total_valid: 1, total_invalid: 0, items: [{ cve_id: cve, aliases: [], justification: 'Reason', scope: 'payments', expires_at: null, valid: true, errors: [], row_count: 1 }] }
}

function setup() {
  const client = new QueryClient()
  const onClose = vi.fn()
  const ui = (isOpen: boolean) => <QueryClientProvider client={client}><ExcelImportModal isOpen={isOpen} onClose={onClose} /></QueryClientProvider>
  const view = render(ui(true))
  return { ...view, onClose, open: (isOpen: boolean) => view.rerender(ui(isOpen)) }
}

async function choose(name: string) {
  const file = new File(['excel'], name, { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' })
  await act(async () => {
    fireEvent.drop(document.querySelector('.pf-v6-c-file-upload')!, {
      dataTransfer: { files: [file], items: [{ kind: 'file', type: file.type, getAsFile: () => file }], types: ['Files'] },
    })
  })
  expect(importExcel).toHaveBeenLastCalledWith(file, false)
  return file
}

function confirm() { return screen.getByRole('button', { name: new RegExp(`${i18n.t('exports.importConfirm')}$`) }) }

beforeEach(async () => {
  vi.mocked(importExcel).mockReset()
  await i18n.changeLanguage('en')
})

describe('Excel import request ownership', () => {
  it('discards an older preview and confirms only the successfully previewed file', async () => {
    const first = deferred()
    const second = deferred()
    vi.mocked(importExcel).mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise).mockResolvedValueOnce({ created: [], failed: [] })
    setup()
    await choose('A.xlsx')
    const selected = await choose('B.xlsx')
    expect(confirm()).toBeDisabled()
    await act(async () => { second.resolve(preview('CVE-B')) })
    await act(async () => { first.resolve(preview('CVE-A')) })
    expect(screen.queryByText('CVE-A')).not.toBeInTheDocument()
    expect(screen.getByText('CVE-B')).toBeInTheDocument()
    fireEvent.click(confirm())
    expect(importExcel).toHaveBeenLastCalledWith(selected, true)
  })

  it.each(['resolve', 'reject'] as const)('keeps the latest request loading when an older request settles: %s', async (settlement) => {
    const first = deferred()
    const second = deferred()
    vi.mocked(importExcel).mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    setup()
    await choose('A.xlsx')
    await choose('B.xlsx')
    await act(async () => {
      if (settlement === 'resolve') first.resolve(preview('CVE-A'))
      else first.reject(new Error('Old failure'))
    })
    expect(screen.getByLabelText(i18n.t('common.loading'))).toBeInTheDocument()
    expect(confirm()).toBeDisabled()
    expect(screen.queryByText('Old failure')).not.toBeInTheDocument()
    await act(async () => { second.resolve(preview('CVE-B')) })
    expect(confirm()).toBeEnabled()
  })

  it.each(['clear', 'close', 'external close', 'unmount'])('discards a pending preview after %s', async (action) => {
    const request = deferred()
    vi.mocked(importExcel).mockReturnValueOnce(request.promise)
    const view = setup()
    await choose('A.xlsx')
    if (action === 'clear') fireEvent.click(screen.getByRole('button', { name: /clear/i }))
    if (action === 'close') fireEvent.click(screen.getByRole('button', { name: i18n.t('common.cancel') }))
    if (action === 'external close') view.open(false)
    if (action === 'unmount') view.unmount()
    await act(async () => { request.resolve(preview('CVE-A')) })
    if (action === 'unmount') setup()
    else view.open(true)
    expect(screen.queryByText('CVE-A')).not.toBeInTheDocument()
    expect(confirm()).toBeDisabled()
  })

  it('does not confirm a file whose preview failed', async () => {
    vi.mocked(importExcel).mockResolvedValueOnce(preview('CVE-A')).mockRejectedValueOnce(new Error('Invalid B'))
    setup()
    await choose('A.xlsx')
    await screen.findByText('CVE-A')
    await choose('B.xlsx')
    await screen.findByText('Invalid B')
    expect(confirm()).toBeDisabled()
    expect(screen.queryByText('CVE-A')).not.toBeInTheDocument()
  })

  it.each(['resolve', 'reject'] as const)('discards a confirmation response after closing: %s', async (settlement) => {
    const request = deferred<ImportConfirmResult>()
    const nextPreview = deferred()
    vi.mocked(importExcel).mockResolvedValueOnce(preview('CVE-A')).mockReturnValueOnce(request.promise).mockReturnValueOnce(nextPreview.promise)
    const view = setup()
    await choose('A.xlsx')
    fireEvent.click(confirm())
    fireEvent.click(screen.getByRole('button', { name: i18n.t('common.cancel') }))
    view.open(false)
    view.open(true)
    await choose('B.xlsx')
    await act(async () => {
      if (settlement === 'resolve') request.resolve({ created: [], failed: [] })
      else request.reject(new Error('Old confirmation failed'))
    })
    expect(screen.queryByText('Old confirmation failed')).not.toBeInTheDocument()
    expect(screen.getByLabelText(i18n.t('common.loading'))).toBeInTheDocument()
    expect(confirm()).toBeDisabled()
    await act(async () => { nextPreview.resolve(preview('CVE-B')) })
    expect(screen.getByText('CVE-B')).toBeInTheDocument()
    expect(confirm()).toBeEnabled()
  })
})
