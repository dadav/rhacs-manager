import { describe, expect, it } from 'vitest'
import { formatDate, formatDateTime } from './format'

describe('date formatting', () => {
  it('preserves calendar dates in German and English', () => {
    expect(formatDate('2026-12-13', 'de')).toBe('13.12.2026')
    expect(formatDate('2026-12-13', 'en')).toBe('12/13/2026')
  })

  it('still formats timestamps in the local time zone', () => {
    const timestamp = '2026-12-13T00:30:00Z'
    const localDate = new Date(timestamp)
    expect(formatDate(timestamp, 'en')).toBe(localDate.toLocaleDateString('en-US'))
    expect(formatDateTime(timestamp, 'de')).toBe(localDate.toLocaleString('de-DE'))
  })

  it('preserves empty date placeholders', () => {
    expect(formatDate(null, 'de')).toBe('–')
    expect(formatDate(undefined, 'en')).toBe('–')
    expect(formatDate('', 'en')).toBe('–')
  })
})
