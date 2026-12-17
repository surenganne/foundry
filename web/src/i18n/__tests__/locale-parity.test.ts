import { describe, it, expect } from "vitest";
import { parse as parseIcu } from "@formatjs/icu-messageformat-parser";
import { locales, defaultLocale, type Locale } from "../config";
import en from "../../../messages/en.json";

const MESSAGES: Record<Locale, Record<string, unknown>> = { en };

function flatten(obj: Record<string, unknown>, prefix = ""): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(obj)) {
    const key = prefix ? `${prefix}.${k}` : k;
    if (v && typeof v === "object" && !Array.isArray(v)) {
      Object.assign(out, flatten(v as Record<string, unknown>, key));
    } else if (typeof v === "string") {
      out[key] = v;
    }
  }
  return out;
}

const flat: Record<Locale, Record<string, string>> = {
  en: flatten(MESSAGES.en),
};

describe("locale message integrity", () => {
  it(`every registered locale is importable (${locales.join(", ")})`, () => {
    for (const loc of locales) expect(flat[loc], `messages for ${loc}`).toBeDefined();
    expect(defaultLocale).toBe("en");
  });

  it("every en.json value is non-empty and valid ICU", () => {
    for (const [key, val] of Object.entries(flat.en)) {
      expect(val.trim().length, `empty value for ${key}`).toBeGreaterThan(0);
      expect(() => parseIcu(val), `invalid ICU in ${key}`).not.toThrow();
    }
  });
});
