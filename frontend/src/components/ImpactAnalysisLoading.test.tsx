import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render } from '@testing-library/react'
import i18n from '../i18n'
import { ImpactAnalysisLoading } from './ImpactAnalysisLoading'

const FIRST = 'How relevant is CVE-2024-0001 for payments-api?'

function setMotion(allowed: boolean) {
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: (query: string) => ({
      matches: allowed && query === '(prefers-reduced-motion: no-preference)',
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  })
}

function advance(ms: number) {
  for (let done = 0; done < ms; done += 250) {
    act(() => { vi.advanceTimersByTime(Math.min(250, ms - done)) })
  }
}

const message = () => document.querySelector('.impact-analysis-loading__message')
const typed = () => document.querySelector('.impact-analysis-loading__typed')?.textContent
const elapsed = () => document.querySelector('.impact-analysis-loading__elapsed')?.textContent

function renderLoading(deploymentName = 'payments-api') {
  return render(<ImpactAnalysisLoading cveId="CVE-2024-0001" deploymentName={deploymentName} />)
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'Date'] })
})

afterEach(() => {
  vi.useRealTimers()
  Reflect.deleteProperty(window, 'matchMedia')
})

describe('ImpactAnalysisLoading', () => {
  it('types the messages in fixed order, fades out before each switch and keeps the last one', () => {
    setMotion(true)
    renderLoading()
    expect(message()?.textContent).toBe(FIRST)
    expect(typed()).toBe('')
    advance(350)
    expect(typed()).toBe('How releva')
    advance(1400)
    expect(typed()).toBe(FIRST)
    advance(4000)
    expect(message()).toHaveClass('is-leaving')
    advance(250)
    expect(message()?.textContent).toBe('Which components are affected by the vulnerability?')
    expect(message()).not.toHaveClass('is-leaving')
    expect(typed()).toBe('')
    advance(12000)
    expect(message()?.textContent).toBe('What impact could this have on payments-api?')
    advance(42000)
    expect(message()?.textContent).toBe('We are still waiting for the response from OpenShift Lightspeed.')
    advance(60000)
    expect(message()?.textContent).toBe('We are still waiting for the response from OpenShift Lightspeed.')
    expect(elapsed()).toBe('Elapsed time 02:00')
  })

  it('shows the elapsed time as mm:ss', () => {
    setMotion(true)
    renderLoading()
    expect(elapsed()).toBe('Elapsed time 00:00')
    advance(14000)
    expect(elapsed()).toBe('Elapsed time 00:14')
    advance(61000)
    expect(elapsed()).toBe('Elapsed time 01:15')
  })

  it('shows complete messages without typing, cursor or fade when motion is reduced', () => {
    setMotion(false)
    renderLoading()
    expect(typed()).toBe(FIRST)
    expect(document.querySelector('.impact-analysis-loading__cursor')).toBeNull()
    advance(5750)
    expect(message()).not.toHaveClass('is-leaving')
    advance(250)
    expect(typed()).toBe('Which components are affected by the vulnerability?')
  })

  it('uses the real names in German and keeps long names intact', async () => {
    await i18n.changeLanguage('de')
    setMotion(false)
    const longName = 'payments-api-with-an-unusually-long-deployment-name-that-has-to-wrap'
    renderLoading(longName)
    expect(typed()).toBe(`Wie relevant ist CVE-2024-0001 für ${longName}?`)
    expect(elapsed()).toBe('Verstrichene Zeit 00:00')
  })

  it('hides everything from assistive technology', () => {
    renderLoading()
    expect(document.querySelector('.impact-analysis-loading')).toHaveAttribute('aria-hidden', 'true')
  })

  it('clears all timers on unmount', () => {
    setMotion(true)
    const { unmount } = renderLoading()
    advance(1000)
    expect(vi.getTimerCount()).toBeGreaterThan(0)
    unmount()
    expect(vi.getTimerCount()).toBe(0)
  })
})
