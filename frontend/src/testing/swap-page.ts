import { HttpTestingController, type TestRequest } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import type { components } from "../app/api/schema";
import { config } from "../app/config";
import { type OpenApp, openApp } from "./open-app";

export type Swap = components["schemas"]["SwapBody"];
export type SwapEvent = components["schemas"]["EventBody"];

export const ID = "8f14e45f-ceea-467a-9b36-2a1b1c9d0e11";
export const CREATED_AT = "2026-12-23T12:04:00Z";

export function swapBody(changes: Partial<Swap> = {}): Swap {
  return {
    ...(Object.fromEntries([
      ["id", ID],
      ["status", "waiting_deposit"],
      ["reason", null],
      ["deposit_asset", "ETH"],
      ["payout_asset", "SOL"],
      ["rate_type", "floating"],
      ["deposit_amount", "0.002"],
      ["payout_amount", "0.048000000123"],
      ["received_amount", null],
      ["payout_address", "7Yx3bN5qRkT1sVwZ2mPc8LhJ4gFdSaQeWuXyKkQ9d"],
      ["refund", null],
      ["confirmations", null],
      ["deposit_address", "0x66f796bdf4514358ee21cBe26BC296fF0A361f7b"],
      ["seconds_left", 7092],
    ]) as Swap),
    ...changes,
  };
}

export function eventBody(id: number, type: SwapEvent["type"], data: Record<string, string> = {}): SwapEvent {
  return { id, type, data, ...(Object.fromEntries([["created_at", CREATED_AT]]) as Pick<SwapEvent, "created_at">) };
}

export const OPENING = [eventBody(1, "swap_created"), eventBody(2, "waiting_for_deposit", { asset: "ETH" })];

export function atTime(description: string): string {
  const created = new Date(CREATED_AT);
  const clock = [created.getHours(), created.getMinutes()].map((part) => String(part).padStart(2, "0")).join(":");

  return `${clock} ${description}`;
}

export interface SwapPageUnderTest extends OpenApp {
  text(selector: string): string;
  texts(selector: string): string[];
  lines(): string[];
  stepsDone(): string[];
  request(path: string): Promise<TestRequest>;
  requested(path: string): TestRequest[];
  answer(swap?: Swap, events?: SwapEvent[], after?: number): Promise<void>;
  refuseUnknown(): Promise<void>;
}

function read(element: Element | null): string {
  return element?.textContent?.replace(/\s+/gu, " ").trim() ?? "";
}

function reading(app: OpenApp) {
  function text(selector: string): string {
    return read(app.page.querySelector(selector));
  }

  function texts(selector: string): string[] {
    return [...app.page.querySelectorAll(selector)].map(read);
  }

  function lines(): string[] {
    return [...app.page.querySelectorAll("app-event-log li")].map((line) => [...line.children].map(read).join(" "));
  }

  function stepsDone(): string[] {
    return [...app.page.querySelectorAll("app-steps li")].map((step) => {
      const mark = ["failed", "refunded", "done"].find((name) => step.classList.contains(name));

      return mark ?? (step.getAttribute("aria-current") === "step" ? "current" : "ahead");
    });
  }

  return { text, texts, lines, stepsDone };
}

function answering(app: OpenApp) {
  function requested(path: string): TestRequest[] {
    return TestBed.inject(HttpTestingController).match(`${config.backendUrl}${path}`);
  }

  async function request(path: string): Promise<TestRequest> {
    await app.wait(0);

    return TestBed.inject(HttpTestingController).expectOne(`${config.backendUrl}${path}`);
  }

  async function answer(swap = swapBody(), events = OPENING, after = 0): Promise<void> {
    (await request(`/swaps/${ID}`)).flush(swap);
    (await request(`/swaps/${ID}/events?after=${after}`)).flush(events);
    await app.wait(0);
  }

  async function refuseUnknown(): Promise<void> {
    (await request(`/swaps/${ID}`)).flush({ code: "NOT_FOUND", fields: [], params: {} }, { status: 404, statusText: "Not Found" });
    await app.wait(0);
  }

  return { requested, request, answer, refuseUnknown };
}

export async function openSwap(browserLanguage: string): Promise<SwapPageUnderTest> {
  const app = await openApp(browserLanguage, `/swap/${ID}`);

  return { ...app, ...reading(app), ...answering(app) };
}
