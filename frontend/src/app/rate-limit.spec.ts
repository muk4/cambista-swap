import { HttpTestingController, type TestRequest } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { describe, expect, it } from "vitest";
import { useFakeClock } from "../testing/fake-clock";
import type { OpenApp } from "../testing/open-app";
import { openForm, quoteBody, startedForm } from "../testing/swap-form-page";
import { orderPage } from "../testing/swap-order-page";
import { eventBody, ID, openSwap, type SwapPageUnderTest, swapBody } from "../testing/swap-page";
import { config } from "./config";

const ENGLISH = "Too many attempts. Try again in a minute.";
const POLISH = "Zbyt wiele prób. Spróbuj ponownie za minutę.";
const STARTING = "The server is starting";

function refuse(request: TestRequest): void {
  const body = { code: "RATE_LIMITED", fields: [], params: {} };

  if (request.request.responseType === "text") {
    request.flush(JSON.stringify(body), { status: 429, statusText: "Too Many Requests" });
  } else {
    request.flush(body, { status: 429, statusText: "Too Many Requests" });
  }
}

function healthChecks(): TestRequest[] {
  return TestBed.inject(HttpTestingController).match(`${config.backendUrl}/health`);
}

function alert(page: HTMLElement): string {
  return page.querySelector("[role=alert].message")?.textContent?.trim() ?? "";
}

async function sitOutTheDelay(app: OpenApp, requested: () => TestRequest[]): Promise<void> {
  await app.wait(config.rateLimitedRetryDelayMs - 1);
  expect(requested()).toEqual([]);

  await app.wait(1);
}

async function refuseTheNextPoll(swap: SwapPageUnderTest, after: number): Promise<void> {
  await swap.wait(config.swapRefreshMs);
  refuse(await swap.request(`/swaps/${ID}`));
  await swap.wait(0);
  expect(swap.requested(`/swaps/${ID}/events?after=${after}`)).toEqual([]);
}

describe("swap form refused for too many attempts", () => {
  useFakeClock();

  it.each([
    ["en-US", ENGLISH],
    ["pl-PL", POLISH],
  ])("says so above the button, waits before asking again and recovers on its own (%s)", async (language, message) => {
    const form = await startedForm(language);

    form.health().flush("OK");

    await form.type("0.01");
    refuse(await form.question());
    await form.wait(0);

    expect(alert(form.page)).toBe(message);
    expect(healthChecks()).toEqual([]);
    expect(form.isRejected()).toBe(false);

    await sitOutTheDelay(form, form.pending);
    await form.answer(await form.question(), quoteBody("0.01", "0.24"));

    expect(alert(form.page)).toBe("");
    expect(form.payout.value).toBe("≈ 0.24");
  });

  it("does not say the server is starting when the very first question is refused", async () => {
    const form = await openForm("en-US");

    refuse(form.health());
    refuse(await form.question());
    await form.wait(config.serverStartingNoticeAfterMs + config.serverRetryDelayMs);

    expect(alert(form.page)).toBe(ENGLISH);
    expect(form.page.textContent).not.toContain(STARTING);
    expect(healthChecks()).toEqual([]);
  });
});

describe("new swap refused for too many attempts", () => {
  useFakeClock();

  it.each([
    ["en-US", ENGLISH],
    ["pl-PL", POLISH],
  ])("says so above the button and lets the visitor try again (%s)", async (language, message) => {
    const order = await orderPage(language);

    order.health().flush("OK");
    await order.fill();
    await order.submit();

    refuse(order.posts()[0] as TestRequest);
    await order.wait(0);

    expect(order.message()).toBe(message);
    expect(healthChecks()).toEqual([]);
    expect(order.button.getAttribute("aria-disabled")).toBeNull();
    expect(order.url()).toBe("/");

    await order.submit();

    expect(order.message()).toBe("");
    expect(order.posts()).toHaveLength(1);
  });
});

describe("swap page refused for too many attempts", () => {
  useFakeClock();

  it.each([
    ["en-US", ENGLISH],
    ["pl-PL", POLISH],
  ])("says so, keeps what it has, asks less often and recovers on its own (%s)", async (language, message) => {
    const swap = await openSwap(language);

    (await swap.request("/health")).flush("OK");
    await swap.answer();

    await refuseTheNextPoll(swap, 2);

    expect(alert(swap.page)).toBe(message);
    expect(swap.lines()).toHaveLength(2);
    expect(healthChecks()).toEqual([]);

    await sitOutTheDelay(swap, () => swap.requested(`/swaps/${ID}`));
    await swap.answer(swapBody(), [eventBody(7, "waiting_for_deposit", { asset: "SOL" })], 2);

    expect(alert(swap.page)).toBe("");
    expect(swap.lines()).toHaveLength(3);
  });

  it("says so also when only the events are refused, and when nothing has been shown yet", async () => {
    const swap = await openSwap("en-US");

    (await swap.request(`/swaps/${ID}`)).flush(swapBody());
    refuse(await swap.request(`/swaps/${ID}/events?after=0`));
    await swap.wait(0);

    expect(alert(swap.page)).toBe(ENGLISH);

    await swap.wait(config.rateLimitedRetryDelayMs);
    await swap.answer();

    expect(alert(swap.page)).toBe("");
    expect(swap.lines()).toHaveLength(2);
  });

  it("takes the message back when the next answer is that there is no such swap", async () => {
    const swap = await openSwap("en-US");

    refuse(await swap.request(`/swaps/${ID}`));
    await swap.wait(config.rateLimitedRetryDelayMs);
    await swap.refuseUnknown();

    expect(alert(swap.page)).toBe("");
    expect(swap.text("h1")).toBe("There is no such swap");
  });

  it("waits longer after a refusal than between two refreshes", () => {
    expect(config.rateLimitedRetryDelayMs).toBeGreaterThan(config.swapRefreshMs);
  });
});
