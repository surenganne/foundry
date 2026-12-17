// src/i18n/config.ts
// i18n configuration (English-only)

export const locales = ['en'] as const;
export const defaultLocale = 'en' as const;
export type Locale = (typeof locales)[number];

export const localeNames: Record<Locale, string> = {
  en: 'English',
};

export function detectBrowserLocale(): Locale {
  return defaultLocale;
}
