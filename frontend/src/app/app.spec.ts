import { afterEach, describe, expect, it, vi } from "vitest";
import { openApp } from "../testing/open-app";

function testBar(page: HTMLElement): { text: string; bold: string } {
  const bar = page.querySelector("app-test-network-bar") as HTMLElement;

  return { text: bar.textContent?.trim() ?? "", bold: bar.querySelector("strong")?.textContent ?? "" };
}

function languageButton(page: HTMLElement, label: string): HTMLButtonElement {
  return [...page.querySelectorAll<HTMLButtonElement>("app-header button")].find(
    (button) => button.textContent?.trim() === label,
  ) as HTMLButtonElement;
}

describe("App", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows Polish in a Polish browser, with the word about testing in bold", async () => {
    const { page } = await openApp("pl-PL");

    expect(testBar(page)).toEqual({ text: "Sieć testowa: monety nie mają wartości", bold: "testowa" });
    expect(document.documentElement.lang).toBe("pl");
  });

  it.each(["en-US", "de-DE", "uk"])("shows English in a %s browser", async (browserLanguage) => {
    const { page } = await openApp(browserLanguage);

    expect(testBar(page)).toEqual({ text: "Test network: coins have no value", bold: "Test" });
    expect(document.documentElement.lang).toBe("en");
  });

  it("switches the language from the header without a reload", async () => {
    const { fixture, page } = await openApp("en-US");

    languageButton(page, "PL").click();
    fixture.detectChanges();

    expect(testBar(page).bold).toBe("testowa");
    expect(languageButton(page, "PL").getAttribute("aria-pressed")).toBe("true");
    expect(languageButton(page, "EN").getAttribute("aria-pressed")).toBe("false");

    languageButton(page, "EN").click();
    fixture.detectChanges();

    expect(testBar(page).bold).toBe("Test");
  });
});
