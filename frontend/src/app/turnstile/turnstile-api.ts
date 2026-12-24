import { DOCUMENT } from "@angular/common";
import { InjectionToken, inject } from "@angular/core";
import { config } from "../config";

export interface TurnstileOptions {
  sitekey: string;
  language: string;
  appearance: "interaction-only";
  size: "flexible";
  callback(token: string): void;
  "expired-callback"(): void;
  "error-callback"(): void;
}

export interface TurnstileApi {
  render(container: HTMLElement, options: TurnstileOptions): string;
  reset(widgetId: string): void;
  remove(widgetId: string): void;
}

const loading = new WeakMap<Document, Promise<TurnstileApi>>();

function addScript(page: Document): Promise<TurnstileApi> {
  return new Promise((resolve, reject) => {
    const script = page.createElement("script");

    script.src = config.turnstileScriptUrl;
    script.addEventListener("load", () => resolve((globalThis as unknown as { turnstile: TurnstileApi }).turnstile));
    script.addEventListener("error", () => {
      script.remove();
      loading.delete(page);
      reject(new Error("Turnstile did not load"));
    });
    page.head.append(script);
  });
}

export function loadTurnstile(page: Document): Promise<TurnstileApi> {
  const script = loading.get(page) ?? addScript(page);

  loading.set(page, script);

  return script;
}

export const IS_BOT_CHECK_ON = new InjectionToken<boolean>("Is the bot check on", {
  providedIn: "root",
  factory: () => config.isBotCheckOn,
});

export const TURNSTILE = new InjectionToken<() => Promise<TurnstileApi>>("Turnstile", {
  providedIn: "root",
  factory() {
    const page = inject(DOCUMENT);

    return () => loadTurnstile(page);
  },
});
