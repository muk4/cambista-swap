import { TestBed } from "@angular/core/testing";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { openApp } from "../../testing/open-app";
import { config } from "../config";
import { Texts } from "../texts/texts";
import { loadTurnstile, type TurnstileApi } from "./turnstile-api";

function emptyDocument(): Document {
  return document.implementation.createHTMLDocument();
}

function scripts(page: Document): HTMLScriptElement[] {
  return [...page.head.querySelectorAll<HTMLScriptElement>(`script[src="${config.turnstileScriptUrl}"]`)];
}

describe("Turnstile widget", () => {
  useFakeClock();

  it("is rendered with the site key, shown only when it has to ask, in the language of the page", async () => {
    const { turnstile, wait } = await openApp("pl-PL");

    await wait(0);

    expect(turnstile.widgets.map((widget) => widget.options)).toEqual([
      expect.objectContaining({ sitekey: config.turnstileSiteKey, language: "pl", appearance: "interaction-only" }),
    ]);
  });

  it("is rendered again in the other language", async () => {
    const { turnstile, wait } = await openApp("pl-PL");

    await wait(0);
    TestBed.inject(Texts).use("en");
    await wait(0);

    expect(turnstile.widgets.map((widget) => [widget.options.language, widget.removed])).toEqual([
      ["pl", true],
      ["en", false],
    ]);
  });
});

describe("Turnstile script", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("is added once and gives the interface it brings", async () => {
    const page = emptyDocument();
    const first = loadTurnstile(page);
    const second = loadTurnstile(page);
    const api = {} as TurnstileApi;

    expect(scripts(page)).toHaveLength(1);
    vi.stubGlobal("turnstile", api);
    scripts(page)[0]?.dispatchEvent(new Event("load"));

    expect(await first).toBe(api);
    expect(await second).toBe(api);
    expect(await loadTurnstile(page)).toBe(api);
    expect(scripts(page)).toHaveLength(1);
  });

  it("can be asked for again after it failed to load", async () => {
    const page = emptyDocument();
    const first = loadTurnstile(page);

    scripts(page)[0]?.dispatchEvent(new Event("error"));

    await expect(first).rejects.toThrow();
    expect(scripts(page)).toHaveLength(0);
    loadTurnstile(page).catch(() => undefined);
    expect(scripts(page)).toHaveLength(1);
  });
});
