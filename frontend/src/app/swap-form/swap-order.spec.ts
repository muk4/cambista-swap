import { TestBed } from "@angular/core/testing";
import { Router } from "@angular/router";
import { describe, expect, it, vi } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { quoteBody } from "../../testing/swap-form-page";
import { ETH_ADDRESS, type OrderPage, orderPage, SOL_ADDRESS } from "../../testing/swap-order-page";
import { config } from "../config";

async function sent(order: OrderPage) {
  await order.fill();
  await order.submit();
  const [request] = order.posts();

  return request as NonNullable<typeof request>;
}

function timesSaid(order: OrderPage, sentence: string): number {
  return (order.page.textContent ?? "").split(sentence).length - 1;
}

describe("swap order fields", () => {
  useFakeClock();

  it("names the network of each address and of the wallet to confirm", async () => {
    const order = await orderPage("en-US");

    expect(order.labelOf(order.payoutAddress)).toBe("Payout address, Solana devnet");
    expect(order.labelOf(order.refundAddress)).toBe("Refund address, Ethereum Sepolia");
    expect(order.labelOf(order.confirmation)).toBe("My wallet is on the Ethereum Sepolia test network");
    expect(order.page.textContent).toContain("We will send your funds back here if something goes wrong.");
    expect(order.button.textContent?.trim()).toBe("Create swap");
  });

  it.each([
    ["en-US", "Solana address"],
    ["pl-PL", "Adres Solana"],
  ])("says in an empty field what kind of address belongs in it (%s)", async (language, solana) => {
    const order = await orderPage(language);

    expect([order.payoutAddress.placeholder, order.refundAddress.placeholder]).toEqual([solana, "0x..."]);
  });

  it("speaks Polish in a Polish browser", async () => {
    const order = await orderPage("pl-PL");

    expect(order.labelOf(order.payoutAddress)).toBe("Adres wypłaty, Solana devnet");
    expect(order.labelOf(order.refundAddress)).toBe("Adres zwrotu, Ethereum Sepolia");
    expect(order.labelOf(order.confirmation)).toBe("Mój portfel jest w testowej sieci Ethereum Sepolia");
    expect(order.page.textContent).toContain("Tu odeślemy środki, jeśli coś pójdzie nie tak.");
    expect(order.button.textContent?.trim()).toBe("Utwórz swap");
  });

  it("keeps each address with its network and asks again for the confirmation when the pair turns round", async () => {
    const order = await orderPage("en-US");

    await order.fill();
    await order.choose(order.deposit, "SOL");

    expect([order.payoutAddress.value, order.refundAddress.value]).toEqual([ETH_ADDRESS, SOL_ADDRESS]);
    expect(order.confirmation.checked).toBe(false);
  });

  it("takes spaces and line breaks out of a pasted address", async () => {
    const order = await orderPage("en-US");

    await order.write(order.payoutAddress, `  ${SOL_ADDRESS}\n`);

    expect(order.payoutAddress.value).toBe(SOL_ADDRESS);
  });
});

describe("swap order without everything filled in", () => {
  useFakeClock();

  it.each([
    ["en-US", "Enter the payout address.", "Enter the refund address.", "Confirm your wallet network."],
    ["pl-PL", "Podaj adres wypłaty.", "Podaj adres zwrotu.", "Potwierdź sieć portfela."],
  ])("says next to each field what is missing and sends nothing (%s)", async (language, payout, refund, network) => {
    const order = await orderPage(language);

    await order.submit();

    expect(order.errorUnder("payout-address")).toBe(payout);
    expect(order.errorUnder("refund-address")).toBe(refund);
    expect(order.errorUnder("network")).toBe(network);
    expect(order.payoutAddress.getAttribute("aria-invalid")).toBe("true");
    expect(order.posts()).toEqual([]);
  });

  it("marks an empty amount and sends nothing", async () => {
    const order = await orderPage("en-US");

    await order.fill();
    await order.type("");
    await order.submit();

    expect(order.isRejected()).toBe(true);
    expect(order.posts()).toEqual([]);
  });

  it("takes a message back once its field is corrected", async () => {
    const order = await orderPage("en-US");

    await order.submit();
    await order.write(order.payoutAddress, "So1");
    order.confirmation.click();
    await order.wait(0);

    expect([order.errorUnder("payout-address"), order.errorUnder("network")]).toEqual(["", ""]);
    expect(order.errorUnder("refund-address")).toBe("Enter the refund address.");
  });
});

describe("swap order sending", () => {
  useFakeClock();

  it("sends what was typed with the Turnstile token, and nothing about the payout or the rate", async () => {
    const order = await orderPage("en-US");

    const request = await sent(order);

    expect(request.request.method).toBe("POST");
    expect(request.request.body).toEqual(
      Object.fromEntries([
        ["deposit_asset", "ETH"],
        ["payout_asset", "SOL"],
        ["rate_type", "floating"],
        ["amount", "0.0053"],
        ["payout_address", SOL_ADDRESS],
        ["refund_address", ETH_ADDRESS],
        ["turnstile_token", "token-1"],
      ]),
    );
  });

  it("goes to the page of the new swap", async () => {
    const order = await orderPage("en-US");

    (await sent(order)).flush({ id: "8f14e45f-ceea-467a-9b36-2a1b1c9d0e11" }, { status: 201, statusText: "Created" });
    await vi.dynamicImportSettled();
    await order.wait(0);

    expect(order.url()).toBe("/swap/8f14e45f-ceea-467a-9b36-2a1b1c9d0e11");
  });

  it("gives up the request of somebody who left the page, so a late answer takes them nowhere", async () => {
    const order = await orderPage("en-US");
    const request = await sent(order);

    await TestBed.inject(Router).navigateByUrl("/swap/8f14e45f-ceea-467a-9b36-2a1b1c9d0e11");
    await order.wait(0);

    expect(request.cancelled).toBe(true);
  });

  it("creates one swap from a double click", async () => {
    const order = await orderPage("en-US");

    await order.fill();
    order.button.click();
    order.button.click();
    await order.wait(0);

    expect(order.posts()).toHaveLength(1);
    expect(order.button.getAttribute("aria-disabled")).toBe("true");
  });
});

describe("swap order refused", () => {
  useFakeClock();

  it.each([
    ["en-US", "Incomplete or invalid Solana address.", "Incomplete or invalid Ethereum address."],
    ["pl-PL", "Niepełny lub błędny adres Solana.", "Niepełny lub błędny adres Ethereum."],
  ])("puts a wrong address next to its field (%s)", async (language, payout, refund) => {
    const order = await orderPage(language);

    await order.refuseWith(await sent(order), 422, "VALIDATION", ["payout_address", "refund_address"]);

    expect([order.errorUnder("payout-address"), order.errorUnder("refund-address")]).toEqual([payout, refund]);
    expect(order.message()).toBe("");
    expect(order.button.getAttribute("aria-disabled")).toBeNull();
  });

  it("marks an amount the server no longer accepts, until it is changed", async () => {
    const order = await orderPage("en-US");

    await order.refuseWith(await sent(order), 422, "VALIDATION", ["amount"]);

    expect(order.isRejected()).toBe(true);

    await order.type("0.01");
    await order.answer(await order.question(), quoteBody("0.01", "0.24"));

    expect(order.isRejected()).toBe(false);
  });

  it.each([
    ["en-US", 403, "BOT_CHECK", "We could not check that you are not a bot. Refresh the page."],
    ["pl-PL", 403, "BOT_CHECK", "Nie udało się sprawdzić, czy nie jesteś botem. Odśwież stronę."],
    ["en-US", 503, "PROVIDER_DOWN", "The Ethereum network is temporarily down. Choose another pair."],
    ["pl-PL", 503, "PROVIDER_DOWN", "Sieć Ethereum chwilowo nie działa. Wybierz inną parę."],
  ])("shows the message of the server above the button (%s, %i %s)", async (language, status, code, message) => {
    const order = await orderPage(language);

    await order.refuseWith(await sent(order), status, code, [], Object.fromEntries([["asset", "ETH"]]));

    expect(order.message()).toBe(message);
    expect(order.url()).toBe("/");
  });
});

function short(depositAmount: string, maximum: string | null) {
  return { ...quoteBody(depositAmount, "0.127943"), maximum: maximum ?? "0", shortage: { asset: "SOL", maximum } };
}

function down(asset: string | null, shortage: unknown = null) {
  return { ...quoteBody("0.0053", "0.127943"), ...Object.fromEntries([["down_network", asset]]), shortage };
}

async function askedDuringAnOutage(shortage: unknown = null): Promise<OrderPage> {
  const order = await orderPage("en-US");

  await order.type("0.01");
  await order.answer(await order.question(), down("ETH", shortage));

  return order;
}

describe("swap order during an outage", () => {
  useFakeClock();

  it.each([
    ["en-US", "SOL", "The Solana network is temporarily down. Choose another pair."],
    ["pl-PL", "ETH", "Sieć Ethereum chwilowo nie działa. Wybierz inną parę."],
  ])("says before anything is filled in which network is down, until it works again (%s)", async (language, asset, message) => {
    const order = await orderPage(language);

    expect(order.message()).toBe("");
    await order.wait(config.quoteRefreshMs);
    await order.answer(await order.question(), down(asset));
    expect([order.message(), order.payout.value]).toEqual([message, "≈ 0.127943"]);

    await order.type("0.01");
    expect(order.message()).toBe(message);

    await order.answer(await order.question(), down(null));
    expect(order.message()).toBe("");
  });

  it("names the network rather than a shortage that nobody can use", async () => {
    const order = await askedDuringAnOutage({ asset: "SOL", maximum: null });

    expect(order.message()).toBe("The Ethereum network is temporarily down. Choose another pair.");
  });

  it("forgets what it knew about another pair", async () => {
    const order = await askedDuringAnOutage();

    await order.choose(order.deposit, "SOL");

    expect(order.message()).toBe("");
  });
});

describe("swap order without enough funds", () => {
  useFakeClock();

  it.each([
    ["en-US", "We do not have enough SOL. You can swap at most 0.004 ETH right now."],
    ["pl-PL", "Mamy za mało SOL. Możesz teraz wymienić maksymalnie 0.004 ETH."],
  ])("says before the click how much can be swapped, until the amount fits (%s)", async (language, message) => {
    const order = await orderPage(language);

    await order.type("0.01");
    await order.answer(await order.question(), short("0.01", "0.004"));

    expect(order.message()).toBe(message);
    expect([order.isRejected(), order.payout.value]).toEqual([false, "≈ 0.127943"]);
    expect(order.limits()).toContain("0.004 ETH");

    await order.type("0.004");
    expect(order.message()).toBe("");

    await order.answer(await order.question(), { ...quoteBody("0.004", "0.0776"), maximum: "0.004" });
    expect(order.message()).toBe("");
  });

  it.each([
    ["en-US", "We are out of SOL for now. Choose another pair."],
    ["pl-PL", "Chwilowo nie mamy SOL. Wybierz inną parę."],
  ])("says that a coin is out, without any limits, until another pair is chosen (%s)", async (language, message) => {
    const order = await orderPage(language);

    await order.wait(config.quoteRefreshMs);
    await order.answer(await order.question(), short("0.0053", null));
    expect([order.message(), order.limits()]).toEqual([message, ""]);

    await order.type("0.01");
    expect(order.message()).toBe(message);

    await order.choose(order.deposit, "SOL");
    expect(order.message()).toBe("");
  });

  it("takes the message back on its own once there is enough again", async () => {
    const order = await orderPage("en-US");

    await order.wait(config.quoteRefreshMs);
    await order.answer(await order.question(), short("0.0053", null));
    await order.wait(config.quoteRefreshMs);
    await order.answer(await order.question(), quoteBody("0.0053", "0.127943"));

    expect(order.message()).toBe("");
    expect(order.limits()).toBe("From 0.00132 to 0.03299 ETH (2-50 USD)");
  });
});

describe("swap order refused because of the limits", () => {
  useFakeClock();

  it.each([
    ["en-US", "NO_LIQUIDITY", { asset: "SOL", maximum: "0.004" }, "We do not have enough SOL. You can swap at most 0.004 ETH right now."],
    ["pl-PL", "NO_LIQUIDITY", { asset: "SOL", maximum: "0.004" }, "Mamy za mało SOL. Możesz teraz wymienić maksymalnie 0.004 ETH."],
    ["en-US", "NO_LIQUIDITY", { asset: "SOL" }, "We are out of SOL for now. Choose another pair."],
    ["pl-PL", "NO_LIQUIDITY", { asset: "SOL" }, "Chwilowo nie mamy SOL. Wybierz inną parę."],
    ["en-US", "SWAP_LIMIT", {}, "Too many swaps at once. Try again in a moment."],
    ["pl-PL", "SWAP_LIMIT", {}, "Zbyt wiele swapów naraz. Spróbuj ponownie za chwilę."],
  ])("says so after the click, until another amount is typed (%s, %s, %o)", async (language, code, params, message) => {
    const order = await orderPage(language);

    await order.refuseWith(await sent(order), 503, code, [], params as Record<string, string>);
    expect(order.message()).toBe(message);
    expect(order.button.getAttribute("aria-disabled")).toBeNull();

    await order.type("0.002");
    expect(order.message()).toBe("");
  });
});

describe("swap order after a refusal", () => {
  useFakeClock();

  it("keeps the focus on the button while it sends and after the refusal", async () => {
    const order = await orderPage("en-US");

    order.button.focus();
    const request = await sent(order);

    expect([order.button.disabled, order.button.getAttribute("aria-disabled")]).toEqual([false, "true"]);

    await order.refuseWith(request, 503, "SWAP_LIMIT");

    expect(order.button.getAttribute("aria-disabled")).toBeNull();
    expect(document.activeElement).toBe(order.button);
  });

  it("asks Turnstile for a new token, because one token is good for one try", async () => {
    const order = await orderPage("en-US");

    await order.refuseWith(await sent(order), 403, "BOT_CHECK");
    await order.submit();

    expect(order.turnstile.widgets.map((widget) => widget.resets)).toEqual([1]);
    expect(order.posts()[0]?.request.body.turnstile_token).toBe("token-2");
    expect(order.message()).toBe("");
  });

  it("says the server is starting when there is no answer", async () => {
    const order = await orderPage("en-US");

    (await sent(order)).error(new ProgressEvent("error"));
    await order.wait(0);

    expect([timesSaid(order, "The server is starting, this can take up to a minute."), order.button.getAttribute("aria-disabled")]).toEqual([
      1,
      null,
    ]);
  });

  it("gives up on a request that never ends", async () => {
    const order = await orderPage("en-US");

    await sent(order);
    await order.wait(config.serverRequestTimeoutMs);

    expect([timesSaid(order, "The server is starting, this can take up to a minute."), order.button.getAttribute("aria-disabled")]).toEqual([
      1,
      null,
    ]);
  });
});
