import { describe, expect, it } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { scan } from "../../testing/qr-code";
import { openSwap, type Swap, swapBody } from "../../testing/swap-page";

const BTC_ADDRESS = "tb1qjgx204hxfwuse548jc34fjzg6ffq8pvrqwlex4";
const fromBitcoin = Object.fromEntries([
  ["deposit_asset", "BTC"],
  ["payout_asset", "ETH"],
  ["deposit_amount", "0.00008"],
  ["payout_amount", "0.0032"],
  ["deposit_address", BTC_ADDRESS],
]) as Partial<Swap>;
const toBitcoin = Object.fromEntries([
  ["payout_asset", "BTC"],
  ["payout_address", BTC_ADDRESS],
]) as Partial<Swap>;

describe("swap page with Bitcoin", () => {
  useFakeClock();

  it.each([
    ["en-US", "Do not send real BTC, you will not get it back.", "Address, Bitcoin signet", "Bitcoin signet"],
    ["pl-PL", "Nie wysyłaj prawdziwych BTC, nie odzyskasz ich.", "Adres, Bitcoin signet", "Bitcoin signet"],
  ])("asks for a deposit with a code that holds the address and the amount (%s)", async (language, warning, label, network) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(fromBitcoin));

    expect(swap.page.textContent).toContain(warning);
    expect(swap.text(".deposit-address dt")).toBe(label);
    expect(swap.text(".deposit-address dd")).toBe(BTC_ADDRESS);
    expect(swap.text(".deposit-amount dd")).toBe("0.00008 BTC");
    expect(swap.page.querySelector(`a[href="https://mempool.space/signet/address/${BTC_ADDRESS}"]`)).not.toBeNull();
    const picture = swap.page.querySelector("app-payment-code [role=img]") as Element;

    expect(scan(picture)).toBe(`bitcoin:${BTC_ADDRESS}?amount=0.00008`);
    expect(picture.querySelector("title")?.textContent).toContain(`0.00008 BTC, ${network}`);
  });

  it.each([
    ["en-US", "Wait for deposit confirmations (0/1)", "Usually 10-20 minutes."],
    ["pl-PL", "Poczekaj na potwierdzenia wpłaty (0/1)", "Zwykle kilkanaście minut."],
  ])("says how long the deposit takes (%s)", async (language, title, time) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody({ ...fromBitcoin, status: "confirming", confirmations: { count: 0, required: 1 } }));

    expect(swap.texts("app-instruction > *")).toEqual([title, time]);
  });

  it.each([
    ["en-US", "To address tb1q...lex4. Usually 10-20 minutes."],
    ["pl-PL", "Na adres tb1q...lex4. Zwykle kilkanaście minut."],
  ])("says how long the payout takes (%s)", async (language, details) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody({ ...toBitcoin, status: "paying_out", confirmations: { count: 0, required: 1 } }));

    expect(swap.text("app-instruction p")).toBe(details);
  });

  it.each([
    ["en-US", "We send the refund after the deposit is confirmed, usually within 10-20 minutes."],
    ["pl-PL", "Zwrot wyślemy po potwierdzeniu wpłaty, zwykle w kilkanaście minut."],
  ])("says how long a refund takes (%s)", async (language, time) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody({ ...fromBitcoin, status: "refunding", reason: "late_deposit" }));

    expect(swap.text("app-instruction p")).toContain(time);
  });
});
