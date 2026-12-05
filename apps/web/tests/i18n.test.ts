import assert from 'node:assert/strict'
import { test } from 'node:test'
import { LOCALES, STRINGS, pickLocale, translate } from '../src/i18n/strings.ts'

const keys = Object.keys(STRINGS.en)
const DEVANAGARI = /[ऀ-ॿ]/
const TAMIL = /[஀-௿]/
const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()

test('the five languages are English, Hindi, Tamil, Hinglish and Tanglish', () => {
  assert.deepEqual([...LOCALES], ['en', 'hi', 'ta', 'hinglish', 'tanglish'])
})

test('every language has every string, none empty, and no stray keys', () => {
  for (const locale of LOCALES) {
    assert.deepEqual(Object.keys(STRINGS[locale]).sort(), [...keys].sort(), `${locale} keys`)
    for (const key of keys) {
      assert.ok((STRINGS[locale] as Record<string, string>)[key].trim() !== '', `${locale}.${key} is empty`)
    }
  }
})

test('placeholders match English in every language', () => {
  for (const locale of LOCALES) {
    for (const key of keys) {
      const text = (STRINGS[locale] as Record<string, string>)[key]
      assert.deepEqual(placeholders(text), placeholders((STRINGS.en as Record<string, string>)[key]), `${locale}.${key}`)
    }
  }
})

test('scripts match the language: Hindi in Devanagari, Tamil in Tamil, the Latin ones in Latin only', () => {
  const body = 'welcome.body'
  assert.match((STRINGS.hi as Record<string, string>)[body], DEVANAGARI)
  assert.match((STRINGS.ta as Record<string, string>)[body], TAMIL)
  for (const locale of ['en', 'hinglish', 'tanglish'] as const) {
    for (const key of keys) {
      const text = (STRINGS[locale] as Record<string, string>)[key]
      assert.doesNotMatch(text, DEVANAGARI, `${locale}.${key} has Devanagari`)
      assert.doesNotMatch(text, TAMIL, `${locale}.${key} has Tamil script`)
    }
  }
  for (const key of keys) {
    assert.doesNotMatch((STRINGS.hi as Record<string, string>)[key], TAMIL, `hi.${key}`)
    assert.doesNotMatch((STRINGS.ta as Record<string, string>)[key], DEVANAGARI, `ta.${key}`)
  }
})

test('translate fills placeholders and falls back to English for an unknown language or key', () => {
  assert.equal(translate('en', 'v.meta', { n: 3 }), 'Order voucher · draft v3')
  assert.match(translate('hi', 'v.meta', { n: 3 }), /v3/)
  assert.equal(translate('xx', 'welcome.start'), STRINGS.en['welcome.start'])
  assert.equal(translate('en', 'no.such.key'), 'no.such.key')
})

test('the saved language wins, then the browser language, then English', () => {
  assert.equal(pickLocale('tanglish', 'hi-IN'), 'tanglish')
  assert.equal(pickLocale('nonsense', 'hi-IN'), 'hi')
  assert.equal(pickLocale(null, 'ta-IN'), 'ta')
  assert.equal(pickLocale(null, 'en-GB'), 'en')
  assert.equal(pickLocale(null, undefined), 'en')
})
