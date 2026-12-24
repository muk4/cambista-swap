import { describe, expect, it } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { atTime, eventBody, ID, openSwap, type Swap, type SwapPageUnderTest, swapBody } from "../../testing/swap-page";

const failed = {
  status: "failed",
  reason: "payment_failed",
  confirmations: { count: 0, required: 1 },
  ...Object.fromEntries([
    ["received_amount", "0.00201"],
    ["leaves_further_deposits", true],
    ["contact_email", "us@demo.example"],
  ]),
} satisfies Partial<Swap>;
const refund = Object.fromEntries([
  ["received_amount", "0.5"],
  ["sent_amount", null],
]) as Swap["refund"];

function emailOf(swap: SwapPageUnderTest) {
  const link = swap.page.querySelector<HTMLAnchorElement>("app-instruction .failed a");
  const [address, query] = link?.href.split("?") ?? [];

  return { text: link?.textContent?.trim(), address, fields: Object.fromEntries(new URLSearchParams(query)) };
}

const furtherDeposits = {
  "en-US": "Further deposits to this address are not returned automatically. Contact us about them.",
  "pl-PL": "Kolejne wpłaty na ten adres nie wrócą automatycznie. Napisz do nas w ich sprawie.",
};

describe("swap page of a failed payment", () => {
  useFakeClock();

  it.each([
    ["en-US" as const, "The swap failed, contact us", "Your deposit is recorded, do not send another one.", "Contact us", "Failed swap"],
    ["pl-PL" as const, "Swap się nie udał, napisz do nas", "Twoja wpłata jest zapisana, nie wysyłaj kolejnej.", "Napisz do nas", "Nieudany swap"],
  ])("says whom to write to, with a link to the swap in the email (%s)", async (language, title, details, contact, subject) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(failed));

    expect(swap.texts("app-instruction .failed > *")).toEqual([title, details, furtherDeposits[language], contact]);
    expect(emailOf(swap)).toEqual({
      text: contact,
      address: "mailto:us@demo.example",
      fields: { subject, body: `${location.origin}/swap/${ID}` },
    });
    expect(swap.page.querySelector<HTMLAnchorElement>(".failed a")?.href).not.toContain("+");
  });

  it("marks the payout as the step that failed", async () => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody(failed));

    expect(swap.texts("app-steps li")).toEqual(["Deposit", "Confirmations", "Payout", "Done"]);
    expect(swap.stepsDone()).toEqual(["done", "done", "failed", "ahead"]);
    expect(swap.text(".pair")).toBe("0.00201 ETH →to 0.048 SOL");
  });

  it("marks the refund as the step that failed", async () => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody({ ...failed, ...Object.fromEntries([["received_amount", null]]), refund }));

    expect(swap.texts("app-steps li")).toEqual(["Deposit", "Refund", "Refunded"]);
    expect(swap.stepsDone()).toEqual(["done", "failed", "ahead"]);
    expect(emailOf(swap).text).toBe("Contact us");
  });

  it.each([
    ["no address", null],
    ["an empty address", ""],
    ["nothing about it, like an older server", undefined],
  ])("shows no link when the server gives %s", async (_answer, email) => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody({ ...failed, ...Object.fromEntries([["contact_email", email]]) }));

    expect(swap.page.querySelector("app-instruction a")).toBeNull();
    expect(swap.texts("app-instruction .failed > *")).toEqual([
      "The swap failed, contact us",
      "Your deposit is recorded, do not send another one.",
      furtherDeposits["en-US"],
    ]);
  });
});

describe("swap page console of a failed payment", () => {
  useFakeClock();

  it.each([
    ["en-US", "payout", ["Payout failed, retrying (1/3)", "Payout failed"]],
    ["en-US", "refund", ["Refund failed, retrying (1/3)", "Refund failed"]],
    ["pl-PL", "payout", ["Wypłata nieudana, ponawiamy (1/3)", "Wypłata nie powiodła się"]],
    ["pl-PL", "refund", ["Zwrot nieudany, ponawiamy (1/3)", "Zwrot nie powiódł się"]],
  ])("tells about every retry and the end (%s, %s)", async (language, of, lines) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(failed), [
      eventBody(1, "payout_retrying", { of, count: "1", required: "3" }),
      eventBody(2, "error", { of, reason: "payment_failed" }),
      eventBody(3, "payout_retrying", { of: "something else", count: "1", required: "3" }),
    ]);

    expect(swap.lines()).toEqual(lines.map(atTime));
  });
});

describe("swap page of a deposit that was not confirmed in time", () => {
  useFakeClock();

  const unconfirmed = {
    ...failed,
    reason: "no_confirmations",
    confirmations: { count: 0, required: 6 },
    ...Object.fromEntries([["received_amount", null]]),
  } satisfies Partial<Swap>;

  it.each([
    [
      "en-US",
      ["Deposit", "Confirmations", "Payout", "Done"],
      ["The swap failed, contact us", "Your deposit is recorded, do not send another one.", furtherDeposits["en-US"], "Contact us"],
      "No confirmations for 24 hours",
    ],
    [
      "pl-PL",
      ["Wpłata", "Potwierdzenia", "Wypłata", "Gotowe"],
      ["Swap się nie udał, napisz do nas", "Twoja wpłata jest zapisana, nie wysyłaj kolejnej.", furtherDeposits["pl-PL"], "Napisz do nas"],
      "Brak potwierdzeń przez 24 godz.",
    ],
  ])("marks the confirmations as the step that failed and says why in the console (%s)", async (language, steps, instruction, line) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(unconfirmed), [eventBody(1, "error", { reason: "no_confirmations", hours: "24" })]);

    expect(swap.texts("app-steps li")).toEqual(steps);
    expect(swap.stepsDone()).toEqual(["done", "failed", "ahead", "ahead"]);
    expect(swap.texts("app-instruction .failed > *")).toEqual(instruction);
    expect(swap.lines()).toEqual([atTime(line)]);
    expect(swap.text(".pair")).toMatch(/^0\.002 ETH →\w+ ≈ 0\.048 SOL$/u);
  });
});

describe("swap page console of a deposit that arrived after the failure", () => {
  useFakeClock();

  it.each([
    ["en-US", "Deposit of 0.3 ETH detected, not returned automatically, contact us"],
    ["pl-PL", "Wykryto wpłatę 0.3 ETH, nie wróci automatycznie, napisz do nas"],
  ])("says that it stays and to contact us (%s)", async (language, line) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(failed), [eventBody(1, "deposit_detected", { amount: "0.3", asset: "ETH", returned: "no" })]);

    expect(swap.lines()).toEqual([atTime(line)]);
  });
});
