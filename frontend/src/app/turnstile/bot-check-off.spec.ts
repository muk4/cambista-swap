import { TestBed } from "@angular/core/testing";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { openExample } from "../../testing/example-page";
import { useFakeClock } from "../../testing/fake-clock";
import { openedFaucet } from "../../testing/faucet-page";
import { openApp } from "../../testing/open-app";
import { find } from "../../testing/swap-form-page";
import { ETH_ADDRESS, orderPage } from "../../testing/swap-order-page";
import { offer } from "../api/schema";
import { IS_BOT_CHECK_ON, TURNSTILE } from "./turnstile-api";

describe("the bot check of the page", () => {
  it("is on or off as the server's flag says", () => {
    expect(TestBed.inject(IS_BOT_CHECK_ON)).toBe(offer.isBotCheckOn);
  });
});

describe("the page with the bot check off", () => {
  useFakeClock();

  beforeEach(() => {
    TestBed.overrideProvider(IS_BOT_CHECK_ON, { useValue: false });
  });

  it("never asks for Cloudflare's script and leaves no place for the widget", async () => {
    const load = vi.fn();

    TestBed.overrideProvider(TURNSTILE, { useValue: load });
    const { page, wait } = await openApp("pl-PL");

    await wait(0);

    expect(load).not.toHaveBeenCalled();
    expect(find<HTMLElement>(page, "app-turnstile").hidden).toBe(true);
  });

  it("creates a swap at once, without waiting for a token", async () => {
    const order = await orderPage("en-US");

    await order.fill();
    await order.submit();

    expect(order.posts().map((request) => request.request.body.turnstile_token)).toEqual([""]);
    expect(order.turnstile.widgets).toEqual([]);
  });

  it("sends a claim at once, without waiting for a token", async () => {
    const faucet = await openedFaucet("en-US");

    await faucet.write(ETH_ADDRESS);
    await faucet.submit();

    expect(faucet.claims().map((request) => request.request.body.turnstile_token)).toEqual([""]);
    expect(faucet.turnstile.widgets).toEqual([]);
  });

  it("shows a refusal and sends again with the next click", async () => {
    const order = await orderPage("en-US");

    await order.fill();
    await order.submit();
    const [first] = order.posts();

    await order.refuseWith(first as NonNullable<typeof first>, 503, "SWAP_LIMIT");

    expect(order.message()).not.toBe("");

    await order.submit();

    expect(order.posts()).toHaveLength(1);
  });
});

describe("the example with the bot check off", () => {
  useFakeClock();

  beforeEach(() => {
    TestBed.overrideProvider(IS_BOT_CHECK_ON, { useValue: false });
  });

  it("creates an example at once, without a widget, a token or Cloudflare's script", async () => {
    const load = vi.fn();

    TestBed.overrideProvider(TURNSTILE, { useValue: load });
    const example = await openExample("en-US");

    await example.answer();
    const posts = await example.submit();

    expect(posts.map((request) => request.request.body.turnstile_token)).toEqual([""]);
    expect(load).not.toHaveBeenCalled();
    expect(find<HTMLElement>(example.page, "app-turnstile").hidden).toBe(true);
  });
});
