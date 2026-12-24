import { describe, expect, it, vi } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { openSwap, type Swap, type SwapPageUnderTest, swapBody } from "../../testing/swap-page";

const HASH = "0x9f8e7d";
const ETHERSCAN = `https://sepolia.etherscan.io/tx/${HASH}`;
const SOLANA = `https://explorer.solana.com/tx/${HASH}?cluster=devnet`;
const KEPT = ["Copy link"];
const OVER = ["New swap"];

const sent = Object.fromEntries([["payment_tx_hash", HASH]]) as Partial<Swap>;
const refund = Object.fromEntries([
  ["received_amount", "0.5"],
  ["sent_amount", "0.49"],
]) as Swap["refund"];
const reversed = Object.fromEntries([
  ["deposit_asset", "SOL"],
  ["payout_asset", "ETH"],
]) as Partial<Swap>;

function buttons(swap: SwapPageUnderTest): string[] {
  return swap.texts("app-swap-actions button, app-swap-actions a");
}

function explorerLinks(swap: SwapPageUnderTest) {
  return [...swap.page.querySelectorAll<HTMLAnchorElement>("app-instruction app-explorer-link a")].map((link) => [
    link.textContent?.trim(),
    link.getAttribute("href"),
  ]);
}

async function shown(language: string, changes: Partial<Swap>): Promise<SwapPageUnderTest> {
  const swap = await openSwap(language);

  await swap.answer(swapBody(changes));

  return swap;
}

describe("buttons under a swap in each status", () => {
  useFakeClock();

  it.each<[string, Partial<Swap>, string[]]>([
    ["waiting for a deposit", { status: "waiting_deposit" }, KEPT],
    ["waiting for confirmations", { status: "confirming" }, KEPT],
    ["paying out", { status: "paying_out", ...sent }, KEPT],
    ["refunding", { status: "refunding", reason: "wrong_amount", refund, ...sent }, KEPT],
    ["refunding after expiry", { status: "refunding", reason: "late_deposit", refund }, KEPT],
    ["failed payment", { status: "failed", reason: "payment_failed", ...sent }, KEPT],
    ["failed below the fee", { status: "failed", reason: "below_fee" }, KEPT],
    ["failed without confirmations", { status: "failed", reason: "no_confirmations" }, KEPT],
    ["completed", { status: "completed", ...sent }, OVER],
    ["expired, a late deposit still refunded", { status: "expired", ...Object.fromEntries([["refund_until", "2026-12-23T20:04:00Z"]]) }, OVER],
    ["expired for good", { status: "expired" }, OVER],
    ["refunded", { status: "refunded", reason: "wrong_amount", refund, ...sent }, OVER],
    ["refunded after expiry", { status: "refunded", reason: "late_deposit", refund, ...sent }, OVER],
  ])("%s", async (_name, changes, expected) => {
    const swap = await shown("en-US", changes);
    const isPaid = changes.status === "completed" || changes.status === "refunded";

    expect(buttons(swap)).toEqual(expected);
    expect(explorerLinks(swap)).toHaveLength(isPaid ? 1 : 0);
  });

  it("stand between the instruction and the console", async () => {
    const swap = await shown("en-US", { status: "completed" });
    const actions = swap.page.querySelector("app-swap-actions") as Element;
    const before = swap.page.querySelector("app-instruction") as Element;
    const after = swap.page.querySelector("app-event-log") as Element;

    expect(before.compareDocumentPosition(actions)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(actions.compareDocumentPosition(after)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("change as soon as the swap ends", async () => {
    const swap = await shown("en-US", { status: "paying_out" });

    await swap.wait(5000);
    await swap.answer(swapBody({ status: "completed", ...sent }), [], 2);

    expect(buttons(swap)).toEqual(OVER);
    expect(explorerLinks(swap)).toEqual([["See the payout in the explorer", SOLANA]]);
  });
});

describe("new swap from a swap that is over", () => {
  useFakeClock();

  it.each([
    ["en-US", "New swap", "New swap"],
    ["pl-PL", "Nowy swap", "Nowy swap"],
  ])("leads to the form and takes the focus along (%s)", async (language, label, title) => {
    const swap = await shown(language, { status: "expired" });
    const link = swap.page.querySelector("app-swap-actions a") as HTMLAnchorElement;

    expect([link.textContent?.trim(), link.getAttribute("href")]).toEqual([label, "/"]);

    link.focus();
    link.click();
    await vi.waitFor(() => expect(swap.url()).toBe("/"));
    await swap.wait(0);
    expect(swap.text("h1")).toBe(title);
    expect(document.activeElement).toBe(swap.page.querySelector("main"));
  });

  it.each(["ctrlKey", "metaKey", "shiftKey", "altKey"])("keeps the focus on the link when it is opened elsewhere (%s)", async (held) => {
    const swap = await shown("en-US", { status: "expired" });
    const link = swap.page.querySelector("app-swap-actions a") as HTMLAnchorElement;
    const click = new MouseEvent("click", { bubbles: true, cancelable: true, [held]: true });

    link.addEventListener("click", (event) => event.preventDefault());
    link.focus();
    link.dispatchEvent(click);
    await swap.wait(0);

    expect(document.activeElement).toBe(link);
  });
});

describe("explorer link after a payout or a refund", () => {
  useFakeClock();

  it.each<[string, string, Partial<Swap>, string, string]>([
    ["en-US", "a payout in SOL", { status: "completed" }, "See the payout in the explorer", SOLANA],
    ["pl-PL", "a payout in ETH", { status: "completed", ...reversed }, "Zobacz wypłatę w eksploratorze", ETHERSCAN],
    ["en-US", "a refund in ETH", { status: "refunded", refund }, "See the refund in the explorer", ETHERSCAN],
    ["pl-PL", "a refund in SOL", { status: "refunded", refund, ...reversed }, "Zobacz zwrot w eksploratorze", SOLANA],
  ])("shows %s: %s on the network it was sent on", async (language, _name, changes, label, address) => {
    const swap = await shown(language, { ...changes, ...sent });

    expect(explorerLinks(swap)).toEqual([[label, address]]);

    const link = swap.page.querySelector("app-instruction app-explorer-link a") as HTMLAnchorElement;

    expect([link.target, link.rel]).toEqual(["_blank", "noopener"]);
    expect(link.closest(".completed, .refunded")).not.toBeNull();
  });

  it("keeps whatever the server names as the hash inside its own part of the address", async () => {
    const swap = await shown("en-US", { status: "completed", ...Object.fromEntries([["payment_tx_hash", "a/b?c#d"]]) });

    expect(explorerLinks(swap)).toEqual([["See the payout in the explorer", "https://explorer.solana.com/tx/a%2Fb%3Fc%23d?cluster=devnet"]]);
  });

  it.each([
    ["null", null],
    ["nothing about it, like an older server", undefined],
  ])("is not there when the server names %s", async (_answer, hash) => {
    const swap = await shown("en-US", { status: "completed", ...Object.fromEntries([["payment_tx_hash", hash]]) });

    expect(swap.page.querySelector("app-instruction a")).toBeNull();
    expect(buttons(swap)).toEqual(OVER);
  });
});
