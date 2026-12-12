import {
  Divider,
  MenuSearch,
  MenuSearchInput,
  MenuToggle,
  SearchInput,
  Select,
  SelectList,
  SelectOption,
} from '@patternfly/react-core'
import { useMemo, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'

// Sentinel for the "all" option. Cluster and namespace names never start with "__".
const ALL_VALUE = '__all__'

interface SearchableScopeSelectProps {
  options: string[]
  value?: string
  allLabel: string
  searchPlaceholder: string
  ariaLabel: string
  onSelect: (value: string | undefined) => void
}

export function matchScopeOptions(options: string[], search: string): string[] {
  const term = search.trim().toLowerCase()
  if (!term) return options
  return options.filter(option => option.toLowerCase().includes(term))
}

function focusableOptions(menu: HTMLElement | null): HTMLButtonElement[] {
  if (!menu) return []
  return Array.from(menu.querySelectorAll<HTMLButtonElement>('li button:not(:disabled)'))
}

// Local-only filter: typing never changes the scope; only choosing an offered option does.
export function SearchableScopeSelect({
  options,
  value,
  allLabel,
  searchPlaceholder,
  ariaLabel,
  onSelect,
}: SearchableScopeSelectProps) {
  const { t } = useTranslation()
  const [isOpen, setIsOpen] = useState(false)
  const [search, setSearch] = useState('')
  const menuRef = useRef<HTMLDivElement>(null)
  const searchInputRef = useRef<HTMLInputElement>(null)

  const matches = useMemo(() => matchScopeOptions(options, search), [options, search])

  const changeOpen = (open: boolean) => {
    setIsOpen(open)
    if (!open) setSearch('')
  }

  const handleSelect = (_event: unknown, selected: string | number | undefined) => {
    if (selected === undefined) return
    onSelect(selected === ALL_VALUE ? undefined : String(selected))
    changeOpen(false)
  }

  // PF Menu only navigates between list items, so arrows in the search field move into the list here.
  // stopPropagation keeps the Menu's window keydown handler from moving focus a second time.
  const handleSearchKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    const items = focusableOptions(menuRef.current)
    if (items.length === 0) return
    event.preventDefault()
    event.stopPropagation()
    const target = event.key === 'ArrowDown' ? items[0] : items[items.length - 1]
    target.focus()
  }

  const displayValue = value || allLabel

  return (
    <Select
      ref={menuRef}
      isOpen={isOpen}
      onOpenChange={changeOpen}
      onSelect={handleSelect}
      selected={value || ALL_VALUE}
      shouldFocusToggleOnSelect
      aria-label={ariaLabel}
      toggle={(toggleRef) => (
        <MenuToggle
          ref={toggleRef}
          onClick={() => changeOpen(!isOpen)}
          isExpanded={isOpen}
          isFullWidth
          size="sm"
          aria-label={`${ariaLabel}: ${displayValue}`}
        >
          {displayValue}
        </MenuToggle>
      )}
      popperProps={{
        maxWidth: '100%',
        onShown: () => searchInputRef.current?.focus(),
      }}
    >
      <MenuSearch>
        <MenuSearchInput onKeyDown={handleSearchKeyDown}>
          <SearchInput
            ref={searchInputRef}
            value={search}
            placeholder={searchPlaceholder}
            aria-label={searchPlaceholder}
            resetButtonLabel={t('scope.clearSearch')}
            onChange={(_event, next) => setSearch(next)}
            onClear={() => setSearch('')}
          />
        </MenuSearchInput>
      </MenuSearch>
      <Divider />
      <SelectList aria-label={allLabel}>
        <SelectOption value={ALL_VALUE}>{allLabel}</SelectOption>
      </SelectList>
      <Divider />
      <SelectList aria-label={ariaLabel} style={{ maxHeight: 300, overflowY: 'auto' }}>
        {matches.length === 0 ? (
          <SelectOption isDisabled>{t('scope.noResults')}</SelectOption>
        ) : (
          matches.map(option => (
            <SelectOption key={option} value={option}>{option}</SelectOption>
          ))
        )}
      </SelectList>
    </Select>
  )
}
