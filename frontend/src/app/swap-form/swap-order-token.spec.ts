import { TestBed } from "@angular/core/testing";
import { describe, expect, it, vi } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { type OrderPage, orderPage, SOL_ADDRESS } from "../../testing/swap-order-page";
import { config } from "../config";
import { Texts } from "../texts/texts";

const REFUSED = "We could not check that you are not a bot. Refresh the page.";

async function filledBeforeTheToken(): Promise<OrderPage> {
  const order = await orderPage("en-US");

  order.turnstile.widgets[0]?.options["expired-callback"]();
  await order.fill();

  return order;
}

async function blockTheScript(order: OrderPage): Promise<void> {
  vi.spyOn(order.turnstile, "load").mockRejectedValue(new Error("blocked"));

  for (const language of ["pl", "en"] as const) {
    TestBed.inject(Texts).use(language);
    await order.wait(0);
  }
}

async function issue(order: OrderPage, token: string): Promise<void> {
  order.turnstile.widgets.at(-1)?.options.callback(token);
  await order.wait(0);
}

async function fail(order: OrderPage): Promise<void> {
  order.turnstile.widgets.at(-1)?.options["error-callback"]();
  await order.wait(0);
}

function sentTokens(order: OrderPage): unknown[] {
  return order.posts().map((request) => request.request.body.turnstile_token);
}

function state(order: OrderPage) {
  return [order.message(), order.button.getAttribute("aria-disabled") === "true", order.button.getAttribute("aria-busy")];
}

describe("swap order before Turnstile has a token", () => {
  useFakeClock();

  it("waits for it, shows the button busy, and sends once", async () => {
    const order = await filledBeforeTheToken();

    await order.submit();
    order.button.click();
    await order.wait(config.turnstileTimeoutMs - 1);

    expect(order.posts()).toEqual([]);
    expect(state(order)).toEqual(["", true, "true"]);
    expect(order.payoutAddress.value).toBe(SOL_ADDRESS);

    await issue(order, "late-token");

    expect(sentTokens(order)).toEqual(["late-token"]);
  });

  it("gives up when none arrives in time, and the next try can succeed", async () => {
    const order = await filledBeforeTheToken();

    await order.submit();
    await order.wait(config.turnstileTimeoutMs);

    expect(order.posts()).toEqual([]);
    expect(state(order)).toEqual([REFUSED, false, "false"]);
    expect(order.payoutAddress.value).toBe(SOL_ADDRESS);

    await order.submit();

    expect(sentTokens(order)).toEqual(["token-2"]);
  });

  it("gives up as soon as the widget reports an error", async () => {
    const order = await filledBeforeTheToken();

    await order.submit();
    await fail(order);

    expect(state(order)).toEqual([REFUSED, false, "false"]);
    expect(order.posts()).toEqual([]);
  });

  it("sends nothing when the order was changed while waiting", async () => {
    const order = await filledBeforeTheToken();

    await order.submit();
    await order.write(order.payoutAddress, "So11111111111111111111111111111111111111113");

    expect(state(order)).toEqual(["", false, "false"]);

    await issue(order, "late-token");

    expect(order.posts()).toEqual([]);
  });
});

describe("swap order with a used token", () => {
  useFakeClock();

  it("does not send a used token again, and waits for the new one", async () => {
    const order = await orderPage("en-US");

    order.turnstile.answersReset = false;
    await order.fill();
    await order.submit();

    for (const request of order.posts()) {
      await order.refuseWith(request, 403, "BOT_CHECK");
    }

    await order.submit();

    expect(order.posts()).toEqual([]);

    await issue(order, "new-token");

    expect(sentTokens(order)).toEqual(["new-token"]);
  });
});

describe("swap order when Turnstile has failed", () => {
  useFakeClock();

  it.each([
    ["the widget reported an error", fail],
    ["its script could not be loaded", blockTheScript],
  ])("gives up at the click after %s, without the old token", async (_failure, breakIt) => {
    const order = await orderPage("en-US");

    await order.fill();
    await breakIt(order);
    await order.submit();

    expect(order.message()).toBe(REFUSED);
    expect(order.posts()).toEqual([]);
  });
});
