import { describe, expect, it } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { eventBody, openSwap, type Swap, swapBody } from "../../testing/swap-page";

const example = Object.fromEntries([["is_example", true]]) as Partial<Swap>;
const notDeposited = { status: "failed", reason: "payment_failed", ...example } satisfies Partial<Swap>;

describe("swap page of an example", () => {
  useFakeClock();

  it.each([
    [
      "en-US",
      "We are making the deposit for you, you do not need to do anything",
      "Wait for the network to confirm the deposit, usually 1-2 minutes. Below you see what a normal swap shows: the amount and the address to deposit to.",
    ],
    [
      "pl-PL",
      "Wpłacamy za Ciebie, nic nie musisz robić",
      "Poczekaj, aż sieć potwierdzi wpłatę, zwykle 1-2 minuty. Poniżej widzisz to, co w zwykłym swapie: kwotę i adres do wpłaty.",
    ],
  ])("says at the top that the deposit is made for the user, above the usual deposit screen (%s)", async (language, title, text) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(example));

    expect(swap.texts(".example-note p")).toEqual([title, text]);
    expect(swap.page.querySelector("app-swap-page > :first-child")?.classList.contains("example-note")).toBe(true);
    expect(swap.page.querySelector("app-deposit")).not.toBeNull();
  });

  it.each([
    ["a normal swap that waits", swapBody()],
    ["an example that has its deposit", swapBody({ status: "confirming", confirmations: { count: 0, required: 6 }, ...example })],
  ])("does not say it for %s", async (_, body) => {
    const swap = await openSwap("en-US");

    await swap.answer(body);

    expect(swap.page.querySelector(".summary")).not.toBeNull();
    expect(swap.page.querySelector(".example-note")).toBeNull();
  });

  it.each([
    ["en-US", "We could not make the deposit for this example, so nothing was swapped.", "Deposit failed, retrying (1/3)", "Deposit failed"],
    [
      "pl-PL",
      "Nie udało się nam wpłacić w tym przykładzie, więc nic nie wymieniliśmy.",
      "Wpłata nieudana, ponawiamy (1/3)",
      "Wpłata nie powiodła się",
    ],
  ])("says that the deposit could not be made (%s)", async (language, details, retrying, failed) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(notDeposited), [
      eventBody(1, "payout_retrying", { of: "deposit", count: "1", required: "3" }),
      eventBody(2, "error", { of: "deposit", reason: "payment_failed" }),
    ]);

    expect(swap.texts("app-instruction .failed > p")).toEqual([details]);
    expect(swap.stepsDone()).toEqual(["failed", "ahead", "ahead", "ahead"]);
    expect(swap.lines().map((line) => line.replace(/^\S+ /u, ""))).toEqual([retrying, failed]);
  });
});

describe("swap page of an example that failed after the deposit", () => {
  useFakeClock();

  it("does not blame the deposit when the reason is another one and nothing is confirmed", async () => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody({ ...notDeposited, reason: "below_fee" }));

    expect(swap.texts("app-instruction .failed > p")[0]).toBe(
      "The deposit is smaller than the refund fee, we cannot send it back. Your deposit is recorded, do not send another one.",
    );
  });
});
