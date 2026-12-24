import { describe, expect, it } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { atTime, clockAt, eventBody, openSwap, type Swap, swapBody } from "../../testing/swap-page";
import { config } from "../config";

const REFUND_UNTIL = "2026-12-23T20:04:00Z";
const late = { reason: "late_deposit", confirmations: { count: 0, required: 6 } } satisfies Partial<Swap>;

function left(seconds: number): Swap {
  return swapBody(Object.fromEntries([["seconds_left", seconds]]));
}

function lateRefund(status: Swap["status"], sent: string | null): Swap {
  const refund = Object.fromEntries([
    ["received_amount", "0.002"],
    ["sent_amount", sent],
  ]) as Swap["refund"];

  return swapBody({ ...late, status, refund });
}

describe("swap page of an expired swap", () => {
  useFakeClock();

  it.each([
    [
      "en-US",
      ["Deposit", "Expired"],
      "Time is up, do not send a deposit",
      `A deposit that arrives by ${clockAt(REFUND_UNTIL)} will be refunded, minus the network fee.`,
    ],
    [
      "pl-PL",
      ["Wpłata", "Wygasł"],
      "Czas minął, nie wysyłaj wpłaty",
      `Wpłatę, która dotrze do ${clockAt(REFUND_UNTIL)}, zwrócimy, minus opłata sieciowa.`,
    ],
  ])("says that time is up and until when a late deposit goes back (%s)", async (language, names, title, details) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(Object.fromEntries([...Object.entries({ status: "expired" }), ["refund_until", REFUND_UNTIL]])));

    expect(swap.texts("app-steps li")).toEqual(names);
    expect(swap.stepsDone()).toEqual(["ahead", "expired"]);
    expect(swap.text("app-steps [aria-current=step]")).toBe(names[1]);
    expect(swap.texts("app-instruction .expired > *")).toEqual([title, details]);
    expect(swap.page.querySelector(".time-left, .deposit-address, .warning")).toBeNull();
  });

  it("promises nothing once a late deposit is no longer refunded", async () => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody({ status: "expired" }));

    expect(swap.texts("app-instruction .expired > *")).toEqual(["Time is up, do not send a deposit"]);
  });

  it.each([
    ["en-US", "Swap expired", "Deposit after the deadline"],
    ["pl-PL", "Swap wygasł", "Wpłata po terminie"],
  ])("tells about the expiry and the late deposit in the console (%s)", async (language, expired, deposited) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody({ status: "refunding", ...late }), [eventBody(1, "swap_expired"), eventBody(2, "late_deposit")]);

    expect(swap.lines()).toEqual([atTime(expired), atTime(deposited)]);
  });
});

describe("swap page of a deposit after the deadline", () => {
  useFakeClock();

  it.each([
    ["en-US", "The deposit arrived after the deadline. We send the refund after the deposit is confirmed, usually within 1-2 minutes."],
    ["pl-PL", "Wpłata dotarła po terminie. Zwrot wyślemy po potwierdzeniu wpłaty, zwykle w 1-2 minuty."],
  ])("says why the deposit goes back (%s)", async (language, details) => {
    const swap = await openSwap(language);

    await swap.answer(lateRefund("refunding", null));

    expect(swap.text("app-instruction p")).toBe(details);
    expect(swap.stepsDone()).toEqual(["done", "current", "ahead"]);
  });

  it.each([
    ["en-US", "The deposit arrived after the deadline. Refund: 0.0019 ETH, after the network fee."],
    ["pl-PL", "Wpłata dotarła po terminie. Zwrot: 0.0019 ETH, po odjęciu opłaty sieciowej."],
  ])("says why the deposit went back (%s)", async (language, details) => {
    const swap = await openSwap(language);

    await swap.answer(lateRefund("refunded", "0.0019"));

    expect(swap.text("app-instruction .refunded p")).toBe(details);
  });
});

describe("swap page in the last 10 minutes", () => {
  useFakeClock();

  it.each([
    [config.expiryWarningSeconds + 1, false],
    [config.expiryWarningSeconds, true],
    [252, true],
  ])("marks the time left when %i seconds are left: %s", async (seconds, isMarked) => {
    const swap = await openSwap("en-US");

    await swap.answer(left(seconds));

    expect(swap.page.querySelector(".time-left")?.classList.contains("ending")).toBe(isMarked);
  });

  it("starts to mark it while the page counts down", async () => {
    const swap = await openSwap("en-US");

    await swap.answer(left(config.expiryWarningSeconds + 1));
    await swap.wait(1000);

    expect(swap.text(".time-left.ending")).toBe("Expires in 0:10:00");
  });

  it("warns from 10 minutes", () => {
    expect(config.expiryWarningSeconds).toBe(600);
  });
});
