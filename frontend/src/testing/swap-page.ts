import { HttpTestingController, type TestRequest } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { Router } from "@angular/router";
import { expect, vi } from "vitest";
import type { components } from "../app/api/schema";
import { config } from "../app/config";
import { type OpenApp, openApp } from "./open-app";
import { reading } from "./reading";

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
      ["leaves_further_deposits", false],
      ["contact_email", null],
      ["deposit_address", "0x66f796bdf4514358ee21cBe26BC296fF0A361f7b"],
      ["seconds_left", 7092],
      ["refund_until", null],
      ["payment_tx_hash", null],
      ["is_example", false],
    ]) as Swap),
    ...changes,
  };
}

export function eventBody(id: number, type: SwapEvent["type"], data: Record<string, string> = {}): SwapEvent {
  return { id, type, data, ...(Object.fromEntries([["created_at", CREATED_AT]]) as Pick<SwapEvent, "created_at">) };
}

export const OPENING = [eventBody(1, "swap_created"), eventBody(2, "waiting_for_deposit", { asset: "ETH" })];

export function clockAt(moment: string): string {
  const at = new Date(moment);

  return [at.getHours(), at.getMinutes()].map((part) => String(part).padStart(2, "0")).join(":");
}

export function atTime(description: string): string {
  return `${clockAt(CREATED_AT)} ${description}`;
}

export interface SwapPageUnderTest extends OpenApp {
  text(selector: string): string;
  texts(selector: string): string[];
  lines(): string[];
  stepsDone(): string[];
  url(): string;
  follow(selector: string, address: string): Promise<void>;
  request(path: string): Promise<TestRequest>;
  requested(path: string): TestRequest[];
  answer(swap?: Swap, events?: SwapEvent[], after?: number): Promise<void>;
  refuseUnknown(): Promise<void>;
}

function stepsDone(page: HTMLElement): string[] {
  return [...page.querySelectorAll("app-steps li")].map((step) => {
    const mark = ["failed", "refunded", "expired", "done"].find((name) => step.classList.contains(name));

    return mark ?? (step.getAttribute("aria-current") === "step" ? "current" : "ahead");
  });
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
  const { text, texts, lines } = reading(app.page);

  function url(): string {
    return TestBed.inject(Router).url;
  }

  async function follow(selector: string, address: string): Promise<void> {
    const link = app.page.querySelector(selector) as HTMLAnchorElement;

    link.focus();
    link.click();
    await vi.waitFor(() => expect(url()).toBe(address));
  }

  return {
    ...app,
    text,
    texts,
    lines: () => lines("app-event-log li"),
    stepsDone: () => stepsDone(app.page),
    url,
    follow,
    ...answering(app),
  };
}
