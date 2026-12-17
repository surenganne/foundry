import { describe, it, expect } from "vitest";
import { createTranslator } from "next-intl";
import en from "../../../messages/en.json";

describe("en proposal validation messages", () => {
  it("formats proposal validation keys without missing-message errors", () => {
    const errors: unknown[] = [];
    const t = createTranslator({
      locale: "en",
      messages: en,
      namespace: "proposalValidation",
      onError: (error) => errors.push(error),
    });
    expect(t("title")).toBeTruthy();
    expect(errors).toHaveLength(0);
  });
});
