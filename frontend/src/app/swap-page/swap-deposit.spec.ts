import { describe, expect, it } from "vitest";
import { fakeClipboard } from "../../testing/clipboard";
import { useFakeClock } from "../../testing/fake-clock";
import { quietZone, scan } from "../../testing/qr-code";
import { openSwap, type Swap, type SwapPageUnderTest, swapBody } from "../../testing/swap-page";
import { config } from "../config";

const ETH_ADDRESS = "0x66f796bdf4514358ee21cBe26BC296fF0A361f7b";
const SOL_ADDRESS = "7Yx3bN5qRkT1sVwZ2mPc8LhJ4gFdSaQeWuXyKkQ9d";

const solDeposit = Object.fromEntries([
  ["deposit_asset", "SOL"],
  ["payout_asset", "ETH"],
  ["deposit_amount", "0.048"],
  ["deposit_address", SOL_ADDRESS],
]) as Partial<Swap>;

async function opened(language: string, changes: Partial<Swap> = {}): Promise<SwapPageUnderTest> {
  const swap = await openSwap(language);

  await swap.answer(swapBody(changes));

  return swap;
}

function code(swap: SwapPageUnderTest): Element {
  return swap.page.querySelector("app-payment-code [role=img]") as Element;
}

function button(swap: SwapPageUnderTest, row: string): HTMLButtonElement {
  return swap.page.querySelector(`app-copy-field:has(.${row}) button`) as HTMLButtonElement;
}

function status(swap: SwapPageUnderTest, row: string): string {
  return swap.text(`app-copy-field:has(.${row}) [role=status]`);
}

async function press(swap: SwapPageUnderTest, row: string): Promise<void> {
  button(swap, row).focus();
  button(swap, row).click();
  await swap.wait(0);
}

describe("the QR code of a deposit", () => {
  useFakeClock();

  it.each([
    ["0.002", "2000000000000000"],
    ["0.000000000000000001", "1"],
    ["99999999999999999999.999999999999999999", "99999999999999999999999999999999999999"],
  ])("holds the address, %s ETH in wei and the Sepolia chain ID", async (amount, wei) => {
    const swap = await opened("en-US", Object.fromEntries([["deposit_amount", amount]]));

    expect(scan(code(swap))).toBe(`ethereum:${ETH_ADDRESS}@11155111?value=${wei}`);
  });

  it.each(["0.048", "0.000000001", "99999999999999999999.999999999"])("holds the address and %s SOL", async (amount) => {
    const swap = await opened("en-US", { ...solDeposit, ...Object.fromEntries([["deposit_amount", amount]]) });

    expect(scan(code(swap))).toBe(`solana:${SOL_ADDRESS}?amount=${amount}`);
  });

  it("follows the deposit that the server tells about next", async () => {
    const swap = await opened("en-US");

    await swap.wait(config.swapRefreshMs);
    await swap.answer(swapBody(Object.fromEntries([["deposit_amount", "0.003"]])), [], 2);

    expect(scan(code(swap))).toBe(`ethereum:${ETH_ADDRESS}@11155111?value=3000000000000000`);
  });

  it("is dark on white with a quiet zone of four modules, whatever the page looks like", async () => {
    const swap = await opened("en-US");

    expect(code(swap).querySelector("rect")?.getAttribute("fill")).toBe("#ffffff");
    expect(code(swap).querySelector("path")?.getAttribute("fill")).toBe("#0f172a");
    expect(quietZone(code(swap))).toBe(4);
  });

  it.each([
    ["en-US", "QR code", "QR code with the deposit address and the amount 0.002 ETH, Ethereum Sepolia"],
    ["pl-PL", "Kod QR", "Kod QR z adresem do wpłaty i kwotą 0.002 ETH, Ethereum Sepolia"],
  ])("has a name for a screen reader and a button that shows it on a phone (%s)", async (language, title, name) => {
    const swap = await opened(language);
    const toggle = swap.page.querySelector("app-payment-code button") as HTMLButtonElement;
    const panel = swap.page.querySelector(`#${toggle.getAttribute("aria-controls")}`) as Element;

    expect(code(swap).querySelector("title")?.textContent).toBe(name);
    expect(code(swap).getAttribute("aria-labelledby")).toBe(code(swap).querySelector("title")?.id);
    expect(swap.text("app-payment-code button")).toBe(title);
    expect(toggle.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    expect(panel.contains(code(swap))).toBe(true);
    expect([toggle.getAttribute("aria-expanded"), panel.classList.contains("open")]).toEqual(["false", false]);

    toggle.click();
    await swap.wait(0);

    expect([toggle.getAttribute("aria-expanded"), panel.classList.contains("open")]).toEqual(["true", true]);
  });
});

describe("copying the deposit details", () => {
  useFakeClock();

  it.each([
    ["en-US", "Copy", "Copy the amount", "Amount copied", "Copy the address", "Address copied"],
    ["pl-PL", "Kopiuj", "Kopiuj kwotę", "Skopiowano kwotę", "Kopiuj adres", "Skopiowano adres"],
  ])("copies the amount with a dot and no unit, and the address (%s)", async (language, label, amountName, amountDone, addressName, addressDone) => {
    const writeText = fakeClipboard();
    const swap = await opened(language);

    expect([button(swap, "deposit-amount").textContent?.trim(), button(swap, "deposit-amount").getAttribute("aria-label")]).toEqual([
      label,
      amountName,
    ]);
    expect([button(swap, "deposit-address").textContent?.trim(), button(swap, "deposit-address").getAttribute("aria-label")]).toEqual([
      label,
      addressName,
    ]);

    await press(swap, "deposit-amount");

    expect([status(swap, "deposit-amount"), status(swap, "deposit-address")]).toEqual([amountDone, ""]);
    expect(document.activeElement).toBe(button(swap, "deposit-amount"));

    await press(swap, "deposit-address");

    expect(status(swap, "deposit-address")).toBe(addressDone);
    expect(writeText.mock.calls).toEqual([["0.002"], [ETH_ADDRESS]]);

    await swap.wait(config.copiedNoticeMs);

    expect([status(swap, "deposit-amount"), status(swap, "deposit-address")]).toEqual(["", ""]);
  });

  it.each([
    ["en-US", "deposit-amount", "Could not copy the amount. Copy it yourself.", "Amount", "0.002"],
    ["pl-PL", "deposit-amount", "Nie udało się skopiować kwoty. Skopiuj ją ręcznie.", "Kwota", "0.002"],
    ["en-US", "deposit-address", "Could not copy the address. Copy it yourself.", "Address, Ethereum Sepolia", ETH_ADDRESS],
    ["pl-PL", "deposit-address", "Nie udało się skopiować adresu. Skopiuj go ręcznie.", "Adres, Ethereum Sepolia", ETH_ADDRESS],
  ])("offers the value to copy by hand when the clipboard refuses (%s, %s)", async (language, row, message, label, value) => {
    fakeClipboard(() => Promise.reject(new DOMException("Write permission denied.", "NotAllowedError")));
    const swap = await opened(language);

    await press(swap, row);

    const field = swap.page.querySelector(`app-copy-field:has(.${row}) textarea`) as HTMLTextAreaElement;

    expect(status(swap, row)).toBe(message);
    expect([field.value, field.readOnly, field.getAttribute("aria-label")]).toEqual([value, true, label]);
    expect(document.activeElement).toBe(field);
  });
});

describe("the notice after copying", () => {
  useFakeClock();

  it.each(["deposit-amount", "deposit-address"])("takes no room, so that nothing below it moves (%s)", async (row) => {
    fakeClipboard();
    const swap = await opened("en-US");

    await press(swap, row);

    const notice = getComputedStyle(swap.page.querySelector(`app-copy-field:has(.${row}) [role=status]`) as Element);

    expect([notice.marginTop, notice.lineHeight, notice.marginBottom]).toEqual(["0px", "0.875rem", "-0.875rem"]);
  });

  it("is only the one of the last copy, whichever button made it", async () => {
    fakeClipboard();
    const swap = await opened("en-US");

    function linkStatus() {
      return swap.text("app-copy-link [role=status]");
    }

    await press(swap, "deposit-amount");
    await press(swap, "deposit-address");

    expect([status(swap, "deposit-amount"), status(swap, "deposit-address"), linkStatus()]).toEqual(["", "Address copied", ""]);

    (swap.page.querySelector("app-copy-link button") as HTMLButtonElement).click();
    await swap.wait(0);

    expect([status(swap, "deposit-amount"), status(swap, "deposit-address"), linkStatus()]).toEqual(["", "", "Link copied"]);

    await press(swap, "deposit-amount");

    expect([status(swap, "deposit-amount"), status(swap, "deposit-address"), linkStatus()]).toEqual(["Amount copied", "", ""]);
  });
});

describe("the deposit address in the explorer", () => {
  useFakeClock();

  it.each([
    ["en-US", {}, "See the address in the explorer", `https://sepolia.etherscan.io/address/${ETH_ADDRESS}`],
    ["pl-PL", solDeposit, "Zobacz adres w eksploratorze", `https://explorer.solana.com/address/${SOL_ADDRESS}?cluster=devnet`],
  ])("is one link away (%s)", async (language, changes, text, address) => {
    const swap = await opened(language, changes);
    const link = swap.page.querySelector("app-deposit app-explorer-link a") as HTMLAnchorElement;

    expect([link.textContent, link.getAttribute("href"), link.target, link.rel]).toEqual([text, address, "_blank", "noopener"]);
  });
});

describe("a swap that no longer waits for the deposit", () => {
  useFakeClock();

  it.each(["confirming", "paying_out", "completed", "expired", "refunding", "refunded", "failed"] as const)(
    "shows no code, address or copy button to pay with (%s)",
    async (state) => {
      const swap = await opened("en-US", { status: state });

      expect(swap.page.querySelector("app-payment-code, app-deposit, .deposit-address, .deposit-amount")).toBeNull();
    },
  );

  it("takes the code away as soon as the server says so", async () => {
    const swap = await opened("en-US");

    await swap.wait(config.swapRefreshMs);
    await swap.answer(swapBody({ status: "expired" }), [], 2);

    expect(swap.page.querySelector("app-payment-code, app-deposit")).toBeNull();
  });
});
