import { TestBed } from "@angular/core/testing";
import { describe, expect, it, vi } from "vitest";
import { openExplanation } from "../../testing/explanation-page";
import { useFakeClock } from "../../testing/fake-clock";

function choose(page: HTMLElement, label: string): void {
  [...page.querySelectorAll<HTMLButtonElement>("app-header .languages button")].find((button) => button.textContent?.trim() === label)?.click();
}

async function reopen(browserLanguage: string, path: string) {
  TestBed.resetTestingModule();

  return await openExplanation(browserLanguage, path);
}

function block(): never {
  throw new DOMException("The operation is insecure.", "SecurityError");
}

describe("Chosen language", () => {
  useFakeClock();

  it.each([
    ["en-US", "PL", "Jak to działa"],
    ["pl-PL", "EN", "How it works"],
  ])("is kept by a %s browser for the next page opened after choosing %s", async (browserLanguage, label, title) => {
    const first = await openExplanation(browserLanguage, "/about");

    choose(first.page, label);

    const next = await reopen(browserLanguage, "/how-it-works#test-network");

    expect(next.text("main h1")).toBe(title);
    expect(document.documentElement.lang).toBe(label.toLowerCase());
  });

  it("follows the browser for as long as the visitor has not chosen", async () => {
    await openExplanation("en-US", "/about");

    const next = await reopen("pl-PL", "/about");

    expect(next.text("main h1")).toBe("O projekcie");
  });

  it.each([
    ["en-US", "About"],
    ["pl-PL", "O projekcie"],
  ])("follows a %s browser when the stored value is unknown", async (browserLanguage, title) => {
    localStorage.setItem("language", "de");

    const page = await openExplanation(browserLanguage, "/about");

    expect(page.text("main h1")).toBe(title);
  });

  it("can still be switched when the browser blocks the storage", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(block);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(block);
    const page = await openExplanation("pl-PL", "/about");

    expect(page.text("main h1")).toBe("O projekcie");

    choose(page.page, "EN");
    await page.wait(0);

    expect(page.text("main h1")).toBe("About");
  });
});
