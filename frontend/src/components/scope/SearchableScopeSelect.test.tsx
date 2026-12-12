import { describe, it, expect, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { SearchableScopeSelect, matchScopeOptions } from './SearchableScopeSelect'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: 'en', changeLanguage: vi.fn() },
  }),
}))

const OPTIONS = ['grafana-dev', 'grafana-prod', 'payments', 'Team-A-Grafana']

function renderSelect(value?: string) {
  const onSelect = vi.fn()
  render(
    <SearchableScopeSelect
      options={OPTIONS}
      value={value}
      allLabel="All namespaces"
      searchPlaceholder="Search namespaces"
      ariaLabel="Namespace"
      onSelect={onSelect}
    />,
  )
  return { onSelect }
}

function toggle() {
  return screen.getByRole('button', { name: /^Namespace: / })
}

async function openMenu() {
  fireEvent.click(toggle())
  const search = screen.getByRole('textbox', { name: 'Search namespaces' }) as HTMLInputElement
  await waitFor(() => expect(document.activeElement).toBe(search))
  return search
}

function optionNames() {
  return screen.queryAllByRole('option').map(option => option.textContent)
}

describe('matchScopeOptions', () => {
  it('matches substrings case-insensitively and ignores surrounding whitespace', () => {
    expect(matchScopeOptions(OPTIONS, '  GRAFANA ')).toEqual(['grafana-dev', 'grafana-prod', 'Team-A-Grafana'])
    expect(matchScopeOptions(OPTIONS, '')).toEqual(OPTIONS)
  })
})

describe('SearchableScopeSelect', () => {
  it('shows the current value with a unique accessible name', () => {
    renderSelect('payments')
    expect(toggle()).toHaveAccessibleName('Namespace: payments')
    expect(toggle()).toHaveTextContent('payments')
  })

  it('focuses the search field when opened and lists all options', async () => {
    renderSelect()
    await openMenu()
    expect(optionNames()).toEqual(['All namespaces', ...OPTIONS])
  })

  it('filters by partial, case-insensitive matches and keeps "all" available', async () => {
    renderSelect()
    const search = await openMenu()
    fireEvent.change(search, { target: { value: 'GRAF' } })
    expect(optionNames()).toEqual(['All namespaces', 'grafana-dev', 'grafana-prod', 'Team-A-Grafana'])
  })

  it('clears the search with the clear button', async () => {
    renderSelect()
    const search = await openMenu()
    fireEvent.change(search, { target: { value: 'pay' } })
    expect(optionNames()).toEqual(['All namespaces', 'payments'])
    fireEvent.click(screen.getByRole('button', { name: 'scope.clearSearch' }))
    expect(search.value).toBe('')
    expect(optionNames()).toEqual(['All namespaces', ...OPTIONS])
  })

  it('shows a non-selectable no-results hint next to the "all" option', async () => {
    const { onSelect } = renderSelect()
    const search = await openMenu()
    fireEvent.change(search, { target: { value: 'nothing-matches' } })
    const hint = screen.getByRole('option', { name: 'scope.noResults' })
    expect(hint).toBeDisabled()
    fireEvent.click(hint)
    expect(onSelect).not.toHaveBeenCalled()
    expect(screen.getByRole('option', { name: 'All namespaces' })).toBeInTheDocument()
  })

  it('selects an option from the filtered list and closes', async () => {
    const { onSelect } = renderSelect()
    const search = await openMenu()
    fireEvent.change(search, { target: { value: 'prod' } })
    fireEvent.click(screen.getByRole('option', { name: 'grafana-prod' }))
    expect(onSelect).toHaveBeenCalledWith('grafana-prod')
    await waitFor(() => expect(screen.queryByRole('textbox')).not.toBeInTheDocument())
  })

  it('selecting "all" reports undefined', async () => {
    const { onSelect } = renderSelect('payments')
    await openMenu()
    fireEvent.click(screen.getByRole('option', { name: 'All namespaces' }))
    expect(onSelect).toHaveBeenCalledWith(undefined)
  })

  it('never applies typed text as a value and resets the search on reopen', async () => {
    const { onSelect } = renderSelect()
    const search = await openMenu()
    fireEvent.change(search, { target: { value: 'free-text' } })
    fireEvent.keyDown(search, { key: 'Enter' })
    fireEvent.keyDown(search, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('textbox')).not.toBeInTheDocument())
    expect(onSelect).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(toggle())

    const reopened = await openMenu()
    expect(reopened.value).toBe('')
    expect(optionNames()).toEqual(['All namespaces', ...OPTIONS])
  })

  it('closes on Tab without selecting', async () => {
    const { onSelect } = renderSelect()
    const search = await openMenu()
    fireEvent.keyDown(search, { key: 'Tab' })
    await waitFor(() => expect(screen.queryByRole('textbox')).not.toBeInTheDocument())
    expect(onSelect).not.toHaveBeenCalled()
  })

  it('navigates with arrow keys from the search field and selects with Enter', async () => {
    const { onSelect } = renderSelect()
    const search = await openMenu()
    fireEvent.change(search, { target: { value: 'grafana' } })

    fireEvent.keyDown(search, { key: 'ArrowDown' })
    expect(document.activeElement).toHaveTextContent('All namespaces')

    fireEvent.keyDown(document.activeElement as Element, { key: 'ArrowDown' })
    expect(document.activeElement).toHaveTextContent('grafana-dev')

    fireEvent.keyDown(document.activeElement as Element, { key: 'ArrowDown' })
    expect(document.activeElement).toHaveTextContent('grafana-prod')

    fireEvent.keyDown(document.activeElement as Element, { key: 'Enter' })
    expect(onSelect).toHaveBeenCalledWith('grafana-prod')
  })

  it('ArrowUp from the search field jumps to the last match', async () => {
    renderSelect()
    const search = await openMenu()
    fireEvent.keyDown(search, { key: 'ArrowUp' })
    expect(document.activeElement).toHaveTextContent('Team-A-Grafana')
  })
})
