import i18n from '../i18n'
import { extractApiError } from '../utils/errors'
import { throwIfSessionExpired } from '../utils/sessionExpiry'
import { scopeApiParams, type ScopeParams } from '../hooks/useScope'

const BASE = '/api'

// Tells the backend which language to localize error messages in (mirrors api/client.ts).
function langHeaders(): Record<string, string> {
  return { 'Accept-Language': i18n.language || 'de' }
}

interface ExportFilters {
  search?: string
  severity?: number
  fixable?: boolean
  prioritized_only?: boolean
  subscribed_only?: boolean
  sort_by?: string
  sort_desc?: boolean
  cvss_min?: number
  epss_min?: number
  component?: string
  origin?: string
  risk_status?: string
  remediation_status?: string
  show_remediated?: boolean
  age_min?: number
  age_max?: number
  deployment?: string
  deployment_id?: string
  fix_overdue?: boolean
  kev_only?: boolean
  ransomware_only?: boolean
}

function buildExportQuery(filters: ExportFilters, scope: ScopeParams): string {
  const q = new URLSearchParams()
  Object.entries({ ...filters, ...scopeApiParams(scope) }).forEach(([k, v]) => {
    if (v === undefined || v === null || v === '') return
    q.set(k, String(v))
  })
  q.set('lang', i18n.language)
  const s = q.toString()
  return s ? `?${s}` : ''
}

export async function fetchBlob(url: string): Promise<Blob> {
  const res = await fetch(url, { headers: langHeaders() })
  throwIfSessionExpired(res)
  if (!res.ok) {
    throw new Error(await extractApiError(res))
  }
  return res.blob()
}

export function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

export async function exportPdf(filters: ExportFilters, scope: ScopeParams) {
  const query = buildExportQuery(filters, scope)
  const blob = await fetchBlob(`${BASE}/exports/pdf${query}`)
  const today = new Date().toISOString().slice(0, 10)
  const prefix = i18n.language === 'en' ? 'cve-report' : 'cve-bericht'
  downloadBlob(blob, `${prefix}-${today}.pdf`)
}

export async function exportExcel(filters: ExportFilters, scope: ScopeParams) {
  const query = buildExportQuery(filters, scope)
  const blob = await fetchBlob(`${BASE}/exports/excel${query}`)
  const today = new Date().toISOString().slice(0, 10)
  downloadBlob(blob, `cve-export-${today}.xlsx`)
}

export async function exportCsv(filters: ExportFilters, scope: ScopeParams) {
  const query = buildExportQuery(filters, scope)
  const blob = await fetchBlob(`${BASE}/exports/csv${query}`)
  const today = new Date().toISOString().slice(0, 10)
  downloadBlob(blob, `cve-export-${today}.csv`)
}

export interface ImportPreviewItem {
  cve_id: string
  aliases: string[]
  justification: string
  scope: string
  expires_at: string | null
  valid: boolean
  errors: string[]
  row_count: number
}

export interface ImportPreviewResult {
  items: ImportPreviewItem[]
  total_valid: number
  total_invalid: number
}

export interface ImportConfirmResult {
  created: { cve_id: string; aliases: string[]; ra_id: string }[]
  failed: { cve_id: string; aliases: string[]; error: string }[]
}

export async function importExcel(
  file: File,
  confirm: boolean,
): Promise<ImportPreviewResult | ImportConfirmResult> {
  const formData = new FormData()
  formData.append('file', file)

  const lang = i18n.language
  const res = await fetch(`${BASE}/exports/excel/import?confirm=${confirm}&lang=${lang}`, {
    method: 'POST',
    headers: langHeaders(),
    body: formData,
  })

  throwIfSessionExpired(res)
  if (!res.ok) {
    throw new Error(await extractApiError(res))
  }

  return res.json()
}
