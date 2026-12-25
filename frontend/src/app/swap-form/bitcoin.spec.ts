import { TestBed } from "@angular/core/testing";
import { beforeEach, describe, expect, it } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { openedFaucet } from "../../testing/faucet-page";
import { find, quoteBody } from "../../testing/swap-form-page";
import { type OrderPage, orderPage } from "../../testing/swap-order-page";
import { offer } from "../api/schema";
import { IS_BITCOIN_ON } from "./offered-assets";

const BTC_ADDRESS = "tb1qjgx204hxfwuse548jc34fjzg6ffq8pvrqwlex4";

const PAIRS = [
  ["ETH", "SOL"],
  ["ETH", "BTC"],
  ["SOL", "ETH"],
  ["SOL", "BTC"],
  ["BTC", "ETH"],
  ["BTC", "SOL"],
] as const;

async function answerQuotes(order: OrderPage): Promise<void> {
  for (const request of order.pending().filter((pending) => !pending.cancelled)) {
    await order.answer(request, quoteBody("0.01", "0.2"));
  }
}

function choices(page: HTMLElement): string[][] {
  return ["#deposit-asset", "#payout-asset"].map((field) => [...find<HTMLSelectElement>(page, field).options].map((option) => option.value));
}

describe("Bitcoin on the page", () => {
  it("is on or off as the server's flag says", () => {
    expect(TestBed.inject(IS_BITCOIN_ON)).toBe(offer.isBitcoinOn);
  });
});

describe("the form with Bitcoin off", () => {
  useFakeClock();

  it("does not offer it", async () => {
    TestBed.overrideProvider(IS_BITCOIN_ON, { useValue: false });
    const { page } = await orderPage("en-US");

    expect(choices(page)).toEqual([
      ["ETH", "SOL"],
      ["ETH", "SOL"],
    ]);
    expect(page.textContent).not.toMatch(/BTC|Bitcoin/u);
  });

  it("does not give it from the faucet", async () => {
    TestBed.overrideProvider(IS_BITCOIN_ON, { useValue: false });
    const faucet = await openedFaucet("en-US");

    expect([...faucet.asset().options].map((option) => option.value)).toEqual(["ETH", "SOL"]);
  });
});

describe("the form with Bitcoin on", () => {
  useFakeClock();

  beforeEach(() => {
    TestBed.overrideProvider(IS_BITCOIN_ON, { useValue: true });
  });

  it("offers it on both sides and still starts with ETH to SOL", async () => {
    const order = await orderPage("en-US");

    expect(choices(order.page)).toEqual([
      ["ETH", "SOL", "BTC"],
      ["ETH", "SOL", "BTC"],
    ]);
    expect([order.deposit.value, order.paid.value]).toEqual(["ETH", "SOL"]);
  });

  it.each([
    ["en-US", "Refund address, Bitcoin signet", "My wallet is on the Bitcoin signet test network", "Incomplete or invalid Bitcoin address."],
    ["pl-PL", "Adres zwrotu, Bitcoin signet", "Mój portfel jest w testowej sieci Bitcoin signet", "Niepełny lub błędny adres Bitcoin."],
  ])("creates a swap from BTC and shows a refused address next to its field (%s)", async (language, label, confirmation, error) => {
    const order = await orderPage(language);

    await order.choose(order.deposit, "BTC");
    await order.answer(await order.question(), quoteBody("0.00008", "0.33"));
    expect(order.refundAddress.placeholder).toBe("tb1...");

    expect([order.amount.value, order.labelOf(order.refundAddress), order.labelOf(order.confirmation)]).toEqual(["0.00008", label, confirmation]);

    await order.fill();
    await order.write(order.refundAddress, BTC_ADDRESS);
    await order.submit();
    const [request] = order.posts();

    expect(request?.request.body).toMatchObject(
      Object.fromEntries([
        ["deposit_asset", "BTC"],
        ["payout_asset", "SOL"],
        ["amount", "0.00008"],
        ["refund_address", BTC_ADDRESS],
      ]),
    );

    await order.refuseWith(request as NonNullable<typeof request>, 422, "VALIDATION", ["refund_address"]);

    expect(order.errorUnder("refund-address")).toBe(error);
  });

  it("opens the faucet for BTC when the form sends BTC", async () => {
    const order = await orderPage("en-US");

    await order.choose(order.deposit, "BTC");
    find<HTMLButtonElement>(order.page, "app-faucet button").click();
    await order.wait(0);

    const coin = find<HTMLSelectElement>(order.page, "#faucet-asset");

    expect([...coin.options].map((option) => option.value)).toEqual(["ETH", "SOL", "BTC"]);
    expect(coin.value).toBe("BTC");
  });
});

describe("every pair with Bitcoin on", () => {
  useFakeClock();

  beforeEach(() => {
    TestBed.overrideProvider(IS_BITCOIN_ON, { useValue: true });
  });

  it.each(PAIRS)("creates a swap from %s to %s", async (deposit, payout) => {
    const order = await orderPage("en-US");

    await order.choose(order.deposit, deposit);
    await order.choose(order.paid, payout);
    await answerQuotes(order);
    await order.fill();
    await order.submit();
    const sent = order.posts().map((request) => request.request.body);

    expect(sent).toMatchObject([
      Object.fromEntries([
        ["deposit_asset", deposit],
        ["payout_asset", payout],
      ]),
    ]);
  });
});
