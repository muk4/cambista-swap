import { describe, expect, it } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { atTime, eventBody, ID, openSwap, type Swap, swapBody } from "../../testing/swap-page";

function atTheLimit(email: string | null = "us@demo.example"): Partial<Swap> {
  return Object.fromEntries([
    ["received_amount", "0.002"],
    ["confirmations", { count: 1, required: 1 }],
    ["leaves_further_deposits", true],
    ["contact_email", email],
  ]);
}

const statuses: Swap["status"][] = ["confirming", "paying_out", "completed", "refunding", "refunded"];

describe("swap page of a swap that got too many deposits", () => {
  useFakeClock();

  it.each(statuses)("says that further deposits stay and whom to write to (%s)", async (status) => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody({ ...atTheLimit(), status }));

    const link = swap.page.querySelector<HTMLAnchorElement>(".further-deposits a");
    const query = `subject=${encodeURIComponent("Further deposits")}&body=${encodeURIComponent(`${location.origin}/swap/${ID}`)}`;

    expect(swap.texts(".further-deposits > *")).toEqual([
      "Further deposits to this address are not returned automatically. Contact us about them.",
      "Contact us",
    ]);
    expect(link?.href).toBe(`mailto:us@demo.example?${query}`);
  });

  it("says it in Polish", async () => {
    const swap = await openSwap("pl-PL");

    await swap.answer(swapBody({ ...atTheLimit(), status: "completed" }));

    expect(swap.texts(".further-deposits > *")).toEqual([
      "Kolejne wpłaty na ten adres nie wrócą automatycznie. Napisz do nas w ich sprawie.",
      "Napisz do nas",
    ]);
    expect(swap.page.querySelector<HTMLAnchorElement>(".further-deposits a")?.href).toContain(encodeURIComponent("Kolejne wpłaty"));
  });

  it.each([
    ["en-US", "Further deposits to this address are not returned automatically."],
    ["pl-PL", "Kolejne wpłaty na ten adres nie wrócą automatycznie."],
  ])("does not ask to write when there is no address (%s)", async (language, notice) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody({ ...atTheLimit(null), status: "completed" }));

    expect(swap.texts(".further-deposits > *")).toEqual([notice]);
  });

  it("says it once when the swap failed", async () => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody({ ...atTheLimit(), status: "failed", reason: "payment_failed" }));

    expect(swap.page.querySelector(".further-deposits")).toBeNull();
    expect(swap.text("app-instruction").match(/not returned automatically/gu)).toHaveLength(1);
  });

  it.each([false, undefined])("says nothing while further deposits go back (%s)", async (leaves) => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody({ ...atTheLimit(null), status: "completed", ...Object.fromEntries([["leaves_further_deposits", leaves]]) }));

    expect(swap.page.querySelector(".further-deposits")).toBeNull();
  });
});

describe("swap page console of a swap that got too many deposits", () => {
  useFakeClock();

  it.each([
    ["en-US", "Further deposits are not returned automatically any more, contact us about them"],
    ["pl-PL", "Kolejne wpłaty nie wrócą już automatycznie, napisz do nas w ich sprawie"],
  ])("says it in one line of the console (%s)", async (language, line) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody({ ...atTheLimit(), status: "completed" }), [eventBody(1, "error", { reason: "deposit_limit" })]);

    expect(swap.lines()).toEqual([atTime(line)]);
  });
});
