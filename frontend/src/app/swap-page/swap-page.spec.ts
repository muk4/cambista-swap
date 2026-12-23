import { TestBed } from "@angular/core/testing";
import { describe, expect, it } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { CREATED_AT, eventBody, ID, OPENING, openSwap, type Swap, type SwapEvent, type SwapPageUnderTest, swapBody } from "../../testing/swap-page";
import { config } from "../config";
import { Texts } from "../texts/texts";

function atTime(description: string): string {
  const created = new Date(CREATED_AT);
  const clock = [created.getHours(), created.getMinutes()].map((part) => String(part).padStart(2, "0")).join(":");

  return `${clock} ${description}`;
}

describe("swap page waiting for a deposit", () => {
  useFakeClock();

  it("opens from a direct link and shows the line, the steps, the instruction, the address and the amount", async () => {
    const swap = await openSwap("en-US");

    await swap.answer();

    expect(swap.text(".pair")).toBe("0.002 ETH →to ≈ 0.048 SOL");
    expect([swap.text(".pair [aria-hidden=true]"), swap.text(".pair .visually-hidden")]).toEqual(["→", "to"]);
    expect(swap.texts("app-steps li")).toEqual(["Deposit", "Confirmations", "Payout", "Done"]);
    expect(swap.text("app-steps [aria-current=step]")).toBe("Deposit");
    expect(swap.text("h1")).toBe("Send 0.002 ETH to the address below");
    expect(swap.text("h1 strong")).toBe("0.002");
    expect(swap.page.textContent).toContain("In one transaction, within 2%.");
    expect(swap.texts(".deposit-amount > *")).toEqual(["Amount", "0.002 ETH"]);
    expect(swap.texts(".deposit-address > *")).toEqual(["Address, Ethereum Sepolia", "0x66f796bdf4514358ee21cBe26BC296fF0A361f7b"]);
    expect(swap.text(".time-left")).toBe("Expires in 1:58:12");
  });

  it("speaks Polish, and changes language without asking again", async () => {
    const swap = await openSwap("pl-PL");

    await swap.answer();

    expect(swap.text(".warning")).toBe("Nie wysyłaj prawdziwych ETH, nie odzyskasz ich.");
    expect(swap.text(".pair .visually-hidden")).toBe("na");
    expect(swap.text("h1")).toBe("Wpłać 0.002 ETH na adres poniżej");
    expect(swap.page.textContent).toContain("W jednej transakcji, z dokładnością do 2%.");
    expect(swap.texts("app-steps li")).toEqual(["Wpłata", "Potwierdzenia", "Wypłata", "Gotowe"]);
    expect(swap.text(".time-left")).toBe("Wygasa za 1:58:12");
    expect(swap.lines()).toEqual([atTime("Swap utworzony"), atTime("Czekamy na wpłatę ETH")]);
    expect(swap.texts("app-event-log header > *")).toEqual(["Zdarzenia", "na żywo"]);

    TestBed.inject(Texts).use("en");
    await swap.wait(0);

    expect(swap.lines()).toEqual([atTime("Swap created"), atTime("Waiting for the ETH deposit")]);
  });

  it("warns about real coins above the instruction", async () => {
    const swap = await openSwap("en-US");

    await swap.answer();

    const warning = swap.page.querySelector(".warning") as Element;

    expect(swap.text(".warning")).toBe("Do not send real ETH, you will not get it back.");
    expect(warning.compareDocumentPosition(swap.page.querySelector("h1") as Element)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });
});

describe("swap page amounts and time", () => {
  useFakeClock();

  it("shows a fixed payout without the sign for about", async () => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody(Object.fromEntries([["rate_type", "fixed"]])));

    expect(swap.text(".pair")).toBe("0.002 ETH →to 0.048 SOL");
  });

  it("counts the time left down and takes the time of the server again", async () => {
    const swap = await openSwap("en-US");

    await swap.answer();
    await swap.wait(2100);

    expect(swap.text(".time-left")).toBe("Expires in 1:58:10");

    await swap.wait(config.swapRefreshMs - 2100);
    await swap.answer(swapBody(Object.fromEntries([["seconds_left", 2]])), [], 2);

    expect(swap.text(".time-left")).toBe("Expires in 0:00:02");

    await swap.wait(3000);

    expect(swap.text(".time-left")).toBe("Expires in 0:00:00");
  });
});

const settled = Object.fromEntries([
  ["received_amount", "0.00201"],
  ["payout_amount", "0.0482390001"],
]);
const steps = {
  confirming: { status: "confirming", confirmations: { count: 2, required: 6 } },
  payingOut: { status: "paying_out", confirmations: { count: 0, required: 1 }, ...settled },
  completed: { status: "completed", confirmations: { count: 1, required: 1 }, ...settled },
} satisfies Record<string, Partial<Swap>>;

describe("swap page after the deposit", () => {
  useFakeClock();

  it.each([
    ["en-US", "Wait for deposit confirmations (2/6)", "Usually 1-2 minutes.", "0.002 ETH →to ≈ 0.048 SOL"],
    ["pl-PL", "Poczekaj na potwierdzenia wpłaty (2/6)", "Zwykle 1-2 minuty.", "0.002 ETH →na ≈ 0.048 SOL"],
  ])("counts the deposit confirmations (%s)", async (language, title, time, pair) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(steps.confirming));

    expect(swap.texts("app-instruction > *")).toEqual([title, time]);
    expect(swap.text(".pair")).toBe(pair);
    expect(swap.stepsDone()).toEqual(["done", "current", "ahead", "ahead"]);
    expect(swap.page.querySelector(".time-left, .deposit-address")).toBeNull();
  });

  it.each([
    ["en-US", "Wait for payout confirmations (0/1)", "To address 7Yx3...kQ9d. Usually under a minute.", "0.00201 ETH →to 0.048239 SOL"],
    ["pl-PL", "Poczekaj na potwierdzenia wypłaty (0/1)", "Na adres 7Yx3...kQ9d. Zwykle poniżej minuty.", "0.00201 ETH →na 0.048239 SOL"],
  ])("counts the payout confirmations and shows the actual amounts (%s)", async (language, title, details, pair) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(steps.payingOut));

    expect(swap.texts("app-instruction > *")).toEqual([title, details]);
    expect(swap.text(".pair")).toBe(pair);
    expect(swap.stepsDone()).toEqual(["done", "done", "current", "ahead"]);
  });

  it.each([
    ["en-US", "Done, check your wallet", "0.048239 SOL is at address 7Yx3...kQ9d.", "0.00201 ETH →to 0.048239 SOL"],
    ["pl-PL", "Gotowe, sprawdź swój portfel", "0.048239 SOL jest na adresie 7Yx3...kQ9d.", "0.00201 ETH →na 0.048239 SOL"],
  ])("says where the coins are at the end (%s)", async (language, title, details, pair) => {
    const swap = await openSwap(language);

    await swap.answer(swapBody(steps.completed));

    expect(swap.texts(".completed > *")).toEqual([title, details]);
    expect(swap.text(".pair")).toBe(pair);
    expect(swap.stepsDone()).toEqual(["done", "done", "done", "done"]);
  });
});

describe("swap page console", () => {
  useFakeClock();

  it.each([
    [
      "en-US",
      [
        "Deposit of 0.00201 ETH detected",
        "Deposit confirmations 2/6",
        "Deposit confirmed (6/6)",
        "Rate set, payout 0.048239 SOL",
        "Payout sent",
        "Payout confirmations 0/1",
        "Payout confirmed (1/1)",
        "Swap completed",
      ],
    ],
    [
      "pl-PL",
      [
        "Wykryto wpłatę 0.00201 ETH",
        "Potwierdzenia wpłaty 2/6",
        "Wpłata potwierdzona (6/6)",
        "Kurs ustalony, wypłata 0.048239 SOL",
        "Wypłata wysłana",
        "Potwierdzenia wypłaty 0/1",
        "Wypłata potwierdzona (1/1)",
        "Swap zakończony",
      ],
    ],
  ])("tells the whole story in the console (%s)", async (language, lines) => {
    const swap = await openSwap(language);
    const story: [SwapEvent["type"], Record<string, string>][] = [
      ["deposit_detected", { amount: "0.00201", asset: "ETH" }],
      ["confirmations", { of: "deposit", count: "2", required: "6" }],
      ["deposit_confirmed", { count: "6", required: "6" }],
      ["rate_set", { amount: "0.0482390001", asset: "SOL" }],
      ["payout_sent", {}],
      ["confirmations", { of: "payout", count: "0", required: "1" }],
      ["payout_confirmed", { count: "1", required: "1" }],
      ["swap_completed", {}],
    ];

    await swap.answer(
      swapBody(steps.completed),
      story.map(([type, data], index) => eventBody(index + 1, type, data)),
    );

    expect(swap.lines()).toEqual(lines.map(atTime));
  });
});

async function failTheNextPoll(swap: SwapPageUnderTest): Promise<void> {
  await swap.wait(config.swapRefreshMs);
  (await swap.request(`/swaps/${ID}`)).error(new ProgressEvent("error"));
  await swap.wait(0);
}

describe("swap page refreshing", () => {
  useFakeClock();

  it("asks every 5 seconds, for the events after the last one it has", async () => {
    const swap = await openSwap("en-US");

    await swap.answer();
    await swap.wait(config.swapRefreshMs - 1);
    expect(swap.requested(`/swaps/${ID}`)).toEqual([]);

    await swap.wait(1);
    await swap.answer(swapBody(), [eventBody(7, "waiting_for_deposit", { asset: "SOL" })], 2);

    expect(swap.lines()).toEqual([atTime("Swap created"), atTime("Waiting for the ETH deposit"), atTime("Waiting for the SOL deposit")]);

    await swap.wait(config.swapRefreshMs);
    await swap.answer(swapBody(), [], 7);

    expect(swap.lines()).toHaveLength(3);
  });

  it.each(["completed", "refunded", "failed"] as const)("stops once the swap is %s", async (status) => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody({ status }), OPENING);
    await swap.wait(config.swapRefreshMs * 3);

    expect(swap.requested(`/swaps/${ID}`)).toEqual([]);
    expect(swap.texts("app-event-log header > *")).toEqual(["Events"]);
  });

  it.each(["confirming", "paying_out", "expired", "refunding"] as const)("goes on while the swap is %s", async (status) => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody({ status }));
    await swap.wait(config.swapRefreshMs);

    await swap.answer(swapBody({ status }), [], 2);
    expect(swap.texts("app-event-log header > *")).toEqual(["Events", "live"]);
  });

  it.each(["expired", "refunding", "refunded", "failed"] as const)("gives no instruction yet while the swap is %s", async (status) => {
    const swap = await openSwap("en-US");

    await swap.answer(swapBody({ status }));

    expect(swap.page.querySelector("h1")).toBeNull();
    expect(swap.page.querySelector("app-steps [aria-current=step]")).toBeNull();
  });

  it("keeps what it has and tries again when the server does not answer", async () => {
    const swap = await openSwap("en-US");

    await swap.answer();
    await failTheNextPoll(swap);

    expect(swap.text(".pair")).toBe("0.002 ETH →to ≈ 0.048 SOL");

    await swap.wait(config.serverRetryDelayMs);
    await swap.answer(swapBody(), [], 2);

    expect(swap.lines()).toHaveLength(2);
  });
});

describe("swap page with a server that does not answer", () => {
  useFakeClock();

  it("gives up on a poll that never ends and asks again", async () => {
    const swap = await openSwap("en-US");

    await swap.answer();
    await swap.wait(config.swapRefreshMs);
    const silent = await swap.request(`/swaps/${ID}`);

    await swap.wait(config.serverRequestTimeoutMs);

    expect(silent.cancelled).toBe(true);

    await swap.wait(config.serverRetryDelayMs);
    await swap.answer(swapBody(), [], 2);
  });

  it("checks whether the server is up after a failed poll", async () => {
    const swap = await openSwap("en-US");

    (await swap.request("/health")).flush("OK");
    await swap.answer();
    expect(swap.requested("/health")).toEqual([]);

    await failTheNextPoll(swap);

    expect(swap.requested("/health")).toHaveLength(1);
  });
});

describe("swap page with a bad link", () => {
  useFakeClock();

  it.each([
    ["en-US", "There is no such swap", "Check the link.", "New swap"],
    ["pl-PL", "Nie ma takiego swapu", "Sprawdź link.", "Nowy swap"],
  ])("says there is no such swap and stops asking (%s)", async (language, title, advice, button) => {
    const swap = await openSwap(language);

    await swap.refuseUnknown();
    await swap.wait(config.swapRefreshMs * 3);

    expect(swap.text("h1")).toBe(title);
    expect(swap.page.textContent).toContain(advice);
    expect(swap.text("app-swap-page a")).toBe(button);
    expect(swap.page.querySelector("app-swap-page a")?.getAttribute("href")).toBe("/");
    expect(swap.requested(`/swaps/${ID}`)).toEqual([]);
  });
});
