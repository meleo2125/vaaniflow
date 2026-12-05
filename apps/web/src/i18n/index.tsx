import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { HTML_LANG, LOCALES, LOCALE_NAMES, pickLocale, translate } from './strings'
import type { Key, Locale } from './strings'

const STORAGE_KEY = 'vaaniflow.lang'

type Vars = Record<string, string | number>
type I18n = { locale: Locale; setLocale: (next: Locale) => void; t: (key: Key, vars?: Vars) => string }

const Context = createContext<I18n | null>(null)

function saved(): string | null {
  try {
    return window.localStorage.getItem(STORAGE_KEY)
  } catch {
    return null
  }
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>(() => pickLocale(saved(), window.navigator.language))

  useEffect(() => {
    document.documentElement.lang = HTML_LANG[locale]
  }, [locale])

  const setLocale = useCallback((next: Locale) => {
    setLocaleState(next)
    try {
      window.localStorage.setItem(STORAGE_KEY, next)
    } catch {
      // A private window may refuse storage. The choice still holds until the page closes.
    }
  }, [])

  const value = useMemo<I18n>(
    () => ({ locale, setLocale, t: (key, vars) => translate(locale, key, vars) }),
    [locale, setLocale],
  )
  return <Context.Provider value={value}>{children}</Context.Provider>
}

export function useI18n(): I18n {
  const value = useContext(Context)
  if (!value) throw new Error('useI18n needs I18nProvider')
  return value
}

/** The language picker: a native select, so it works with a keyboard, a screen reader and a phone. */
export function LanguageSelect() {
  const { locale, setLocale, t } = useI18n()
  return (
    <label className="lang">
      <span>{t('lang.label')}</span>
      <select value={locale} onChange={(event) => setLocale(event.target.value as Locale)}>
        {LOCALES.map((code) => <option key={code} value={code}>{LOCALE_NAMES[code]}</option>)}
      </select>
    </label>
  )
}
