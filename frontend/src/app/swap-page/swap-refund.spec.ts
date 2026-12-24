import { describe, expect, it } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { atTime, eventBody, openSwap, type Swap, swapBody } from "../../testing/swap-page";

function refund(sentAmount: string | null): Pick<Swap, "refund"> {
  return {
    refund: Object.fromEntries([
      ["received_amount", "0.0100000000000001"],
      ["sent_amount", sentAmount],
    ]) as Swap["refund"],
  };
}

const refunds = {
  refunding: { status: "refunding", reason: "wrong_amount", confirmations: { count: 0, required: 6 }, ...refund(null) },
  refunded: { status: "refunded", reason: "wrong_amount", confirmations: { count: 6, required: 6 }, ...refund("0.0098900000000001") },
  belowFee: { status: "failed", reason: "below_fee", confirmations: { count: 0, required: 6 }, ...refund(null) },
} satisfies Record<string, Partial<Swap>>;

describe("swap page of a deposit of a wrong amount", () => {
  useFakeClock();

  it.each([
    [
      "en-US",
      ["Deposit", "Refund", "Refunded"],
      "We are refunding your deposit",
      "You sent 0.0100000000000001 instead of 0.002 ETH. We send the refund after the deposit is confirmed, usually within 1-2 minutes.",
    ],
    [
      "pl-PL",
      ["Wpłata", "Zwrot", "Zwrócono"],
      "Zwracamy Twoją wpłatę",
      "Wpłacono 0.0100000000000001 zamiast 0.002 ETH. Zwrot wyślemy po potwierdzeniu wpłaty, zwykle w 1-2 minuty.",
    ],
  ])("says why and when the deposit goes back (%s)", async (language, names, title, details) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(refunds.refunding));

    expect(swap.texts("app-steps li")).toEqual(names);
    expect(swap.stepsDone()).toEqual(["done", "current", "ahead"]);
    expect(swap.texts("app-instruction > *")).toEqual([title, details]);
    expect(swap.text(".pair")).toMatch(/^0\.002 ETH →\w+ ≈ 0\.048 SOL$/u);
    expect(swap.page.querySelector(".time-left, .deposit-address")).toBeNull();
  });

  it.each([
    ["en-US", "We refunded your deposit", "You sent 0.0100000000000001 instead of 0.002 ETH. Refund: 0.0098900000000001 ETH, after the network fee."],
    ["pl-PL", "Zwróciliśmy wpłatę", "Wpłacono 0.0100000000000001 zamiast 0.002 ETH. Zwrot: 0.0098900000000001 ETH, po odjęciu opłaty sieciowej."],
  ])("says how much really went back (%s)", async (language, title, details) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(refunds.refunded));

    expect(swap.texts(".refunded > *")).toEqual([title, details]);
    expect(swap.stepsDone()).toEqual(["done", "done", "refunded"]);
    expect(swap.page.querySelector("[aria-current=step]")).toBeNull();
  });

  it.each([
    [
      "en-US",
      "The swap failed, contact us",
      "The deposit is smaller than the refund fee, we cannot send it back. Your deposit is recorded, do not send another one.",
      "Further deposits to this address are not returned automatically. Contact us about them.",
    ],
    [
      "pl-PL",
      "Swap się nie udał, napisz do nas",
      "Wpłata jest mniejsza niż opłata za zwrot, nie możemy jej odesłać. Twoja wpłata jest zapisana, nie wysyłaj kolejnej.",
      "Kolejne wpłaty na ten adres nie wrócą automatycznie. Napisz do nas w ich sprawie.",
    ],
  ])("says that a deposit smaller than the fee stays (%s)", async (language, title, details, furtherDeposits) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(refunds.belowFee));

    expect(swap.texts("app-instruction .failed > *")).toEqual([title, details, furtherDeposits]);
    expect(swap.texts("app-steps li")).toHaveLength(3);
    expect(swap.stepsDone()).toEqual(["done", "failed", "ahead"]);
  });
});

describe("swap page details of a refund", () => {
  useFakeClock();

  it.each([
    [
      "en-US",
      [
        "Deposit of 0.01 ETH detected",
        "Amount outside tolerance",
        "Deposit confirmed (6/6)",
        "Refund sent",
        "Refund confirmations 2/6",
        "Refund confirmed (6/6)",
        "The deposit is smaller than the refund fee, we cannot send it back",
      ],
    ],
    [
      "pl-PL",
      [
        "Wykryto wpłatę 0.01 ETH",
        "Kwota poza tolerancją",
        "Wpłata potwierdzona (6/6)",
        "Zwrot wysłany",
        "Potwierdzenia zwrotu 2/6",
        "Zwrot potwierdzony (6/6)",
        "Wpłata jest mniejsza niż opłata za zwrot, nie możemy jej odesłać",
      ],
    ],
  ])("tells about a refund in the console (%s)", async (language, lines) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(refunds.refunded), [
      eventBody(1, "deposit_detected", { amount: "0.01", asset: "ETH" }),
      eventBody(2, "amount_outside_tolerance"),
      eventBody(3, "deposit_confirmed", { count: "6", required: "6" }),
      eventBody(4, "refund_sent"),
      eventBody(5, "confirmations", { of: "refund", count: "2", required: "6" }),
      eventBody(6, "refund_confirmed", { count: "6", required: "6" }),
      eventBody(7, "error", { reason: "below_fee" }),
      eventBody(8, "error", { reason: "something else" }),
    ]);

    expect(swap.lines()).toEqual(lines.map(atTime));
  });

  it("gives the time of the Solana network for a Solana deposit", async () => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody({ ...refunds.refunding, ...Object.fromEntries([["deposit_asset", "SOL"]]) }));

    expect(swap.text("app-instruction p")).toContain("usually within a minute.");
  });

  it("does not blame the fee for a failure with another cause", async () => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody({ status: "failed" }));

    expect(swap.text("app-instruction .failed p")).toBe("Your deposit is recorded, do not send another one.");
  });
});
