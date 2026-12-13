// Shared date/count/CVSS/EPSS formatting helpers.
// `lang` is the active i18n language (e.g. i18n.language); only 'de' vs anything else matters.

export function formatDate(iso: string | null | undefined, lang: string): string {
  if (!iso) return '–'
  const date = /^\d{4}-\d{2}-\d{2}$/.test(iso) ? `${iso}T00:00:00` : iso
  return new Date(date).toLocaleDateString(lang === 'de' ? 'de-DE' : 'en-US')
}

export function formatDateTime(iso: string | null | undefined, lang: string): string {
  if (!iso) return '–'
  return new Date(iso).toLocaleString(lang === 'de' ? 'de-DE' : 'en-US')
}

export function formatCvss(score: number): string {
  return score.toFixed(1)
}

export function formatEpssPercent(score: number): string {
  return `${(score * 100).toFixed(1)}%`
}

// Compact chart axis date ("dd.mm."), taking a plain YYYY-MM-DD day in local time.
export function formatDayMonth(isoDay: string, lang: string): string {
  const parts = new Intl.DateTimeFormat(lang, { day: '2-digit', month: '2-digit' }).formatToParts(
    new Date(`${isoDay}T00:00:00`),
  )
  return `${parts.find(part => part.type === 'day')?.value}.${parts.find(part => part.type === 'month')?.value}.`
}

// Month label from a plain YYYY-MM-DD day in local time, so the first of a
// month never shifts into the previous month. 'short' = axis tick, 'long' = tooltip title.
export function formatMonthYear(isoDay: string, lang: string, style: 'short' | 'long'): string {
  const options: Intl.DateTimeFormatOptions = style === 'short'
    ? { month: 'short', year: '2-digit' }
    : { month: 'long', year: 'numeric' }
  return new Date(`${isoDay}T00:00:00`).toLocaleDateString(lang === 'de' ? 'de-DE' : 'en-US', options)
}

export function formatCount(value: number, lang: string): string {
  return value.toLocaleString(lang === 'de' ? 'de-DE' : 'en-US')
}
