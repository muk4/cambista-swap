import { TestBed } from "@angular/core/testing";
import { describe, expect, it } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { ETH_ADDRESS, type FaucetPage, openedFaucet } from "../../testing/faucet-page";
import { find } from "../../testing/swap-form-page";
import { IS_BITCOIN_ON } from "../swap-form/offered-assets";

async function sending(browserLanguage: string): Promise<FaucetPage> {
  const faucet = await openedFaucet(browserLanguage);

  await faucet.write(ETH_ADDRESS);
  await faucet.submit();

  return faucet;
}

describe("the faucet next to the form", () => {
  useFakeClock();

  it.each([
    ["en-US", "Get test coins", "Test coins", "Coin", "Your address, Ethereum Sepolia", "Get 0.00625 ETH", "Close"],
    ["pl-PL", "Odbierz testowe monety", "Testowe monety", "Moneta", "Twój adres, Ethereum Sepolia", "Odbierz 0.00625 ETH", "Zamknij"],
  ])("opens a dialog with the coin, the address and the amount (%s)", async (language, open, title, coin, address, get, close) => {
    const faucet = await openedFaucet(language);

    expect(faucet.opener.textContent?.trim()).toBe(open);
    expect(faucet.opener.getAttribute("aria-haspopup")).toBe("dialog");
    expect(faucet.dialog()?.open).toBe(true);
    expect(faucet.dialog()?.getAttribute("aria-labelledby")).toBe("faucet-title");
    expect(faucet.text("#faucet-title")).toBe(title);
    expect(faucet.text('label[for="faucet-asset"]')).toBe(coin);
    expect(faucet.text('label[for="faucet-address"]')).toBe(address);
    expect(faucet.button().textContent?.trim()).toBe(get);
    expect(find(faucet.page, "dialog .close").getAttribute("aria-label")).toBe(close);
    expect(document.activeElement).toBe(faucet.asset());
  });
});

describe("the address of the faucet", () => {
  useFakeClock();

  it("has room for both lines of a long one", async () => {
    const faucet = await openedFaucet("en-US");

    expect(getComputedStyle(faucet.address()).height).toBe("4rem");
  });
});

describe("the coin of the faucet", () => {
  useFakeClock();

  it("starts with the coin the form sends and follows the coin chosen in the dialog", async () => {
    const faucet = await openedFaucet("en-US");

    expect(faucet.asset().value).toBe("ETH");

    await faucet.choose(faucet.asset(), "SOL");

    expect(faucet.button().textContent?.trim()).toBe("Get 0.125 SOL");
    expect(faucet.text('label[for="faucet-address"]')).toBe("Your address, Solana devnet");
  });

  it("starts with SOL when the form sends SOL", async () => {
    const faucet = await openedFaucet("en-US");

    await faucet.close();
    await faucet.choose(faucet.deposit, "SOL");
    faucet.opener.click();
    await faucet.wait(0);

    expect(faucet.asset().value).toBe("SOL");
  });

  it("keeps a separate address for each coin", async () => {
    const faucet = await openedFaucet("en-US");

    await faucet.write(ETH_ADDRESS);
    await faucet.choose(faucet.asset(), "SOL");

    expect(faucet.address().value).toBe("");

    await faucet.write("a-sol-address");
    await faucet.choose(faucet.asset(), "ETH");

    expect(faucet.address().value).toBe(ETH_ADDRESS);

    await faucet.choose(faucet.asset(), "SOL");

    expect(faucet.address().value).toBe("a-sol-address");
  });

  it("closes with the button and gives the focus back to the link", async () => {
    const faucet = await openedFaucet("en-US");

    await faucet.close();

    expect(faucet.dialog()).toBeNull();
    expect(document.activeElement).toBe(faucet.opener);
  });
});

describe("a claim of test coins", () => {
  useFakeClock();

  it("sends the coin, the address and the bot token once, also with a second click", async () => {
    const faucet = await sending("en-US");

    await faucet.submit();
    const [request, ...others] = faucet.claims();

    expect(request?.request.body).toEqual(
      Object.fromEntries([
        ["asset", "ETH"],
        ["address", ETH_ADDRESS],
        ["turnstile_token", expect.stringMatching(/^token-/u)],
      ]),
    );
    expect(others).toEqual([]);
    expect(faucet.button().getAttribute("aria-disabled")).toBe("true");
    expect(faucet.button().getAttribute("aria-busy")).toBe("true");
    expect(faucet.asset().disabled).toBe(true);
    expect(faucet.address().readOnly).toBe(true);
  });

  it("sends once with Enter twice in the address field", async () => {
    const faucet = await openedFaucet("en-US");

    await faucet.write(ETH_ADDRESS);

    for (const _press of [1, 2]) {
      faucet.address().dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
      await faucet.wait(0);
    }

    expect(faucet.claims()).toHaveLength(1);
  });
});

describe("a claim of test coins with its transaction", () => {
  useFakeClock();

  it.each([
    ["en-US", "They usually arrive in under a minute."],
    ["pl-PL", "Dotrą zwykle w niecałą minutę."],
  ])("says that SOL arrives sooner (%s)", async (language, time) => {
    const faucet = await openedFaucet(language);

    await faucet.choose(faucet.asset(), "SOL");
    await faucet.write("a-sol-address");
    await faucet.submit();
    await faucet.grant("abc", "SOL");

    expect(faucet.text("dialog .sent p")).toBe(time);
  });

  it.each([
    ["en-US", "We sent 0.00625 ETH", "They usually arrive in 1-2 minutes.", "See the transaction in the explorer", "Back to the swap"],
    ["pl-PL", "Wysłaliśmy 0.00625 ETH", "Dotrą zwykle w 1-2 minuty.", "Zobacz transakcję w eksploratorze", "Wróć do swapu"],
  ])("says what was sent, links to the transaction and goes back to the swap (%s)", async (language, title, time, link, back) => {
    const faucet = await sending(language);

    await faucet.grant("0xabc");

    expect(faucet.text("dialog h3")).toBe(title);
    expect(document.activeElement).toBe(find(faucet.page, "dialog h3"));
    expect(faucet.text("dialog .sent p")).toBe(time);
    expect(faucet.text("dialog a")).toBe(link);
    expect(faucet.links()).toEqual(["https://sepolia.etherscan.io/tx/0xabc"]);
    expect(faucet.button().textContent?.trim()).toBe(back);

    await faucet.submit();

    expect(faucet.dialog()).toBeNull();
  });
});

describe("a claim of test coins without a transaction yet", () => {
  useFakeClock();

  it.each([
    [
      "en-US",
      "We are sending 0.00625 ETH",
      "It is taking longer than usual. Check your address in the explorer in a moment.",
      "See the address in the explorer",
    ],
    ["pl-PL", "Wysyłamy 0.00625 ETH", "Trwa to dłużej niż zwykle. Sprawdź za chwilę swój adres w eksploratorze.", "Zobacz adres w eksploratorze"],
  ])("links to the address when the transaction is delayed (%s)", async (language, title, delayed, link) => {
    const faucet = await sending(language);

    await faucet.grant(null);

    expect(faucet.text("dialog h3")).toBe(title);
    expect(faucet.text("dialog .sent p")).toBe(delayed);
    expect(faucet.text("dialog a")).toBe(link);
    expect(faucet.links()).toEqual([`https://sepolia.etherscan.io/address/${ETH_ADDRESS}`]);
  });

  it("keeps the claim when the dialog is closed while sending and shows its result on the next opening", async () => {
    const faucet = await sending("en-US");

    await faucet.close();

    expect(faucet.dialog()?.open).toBe(false);
    expect(document.activeElement).toBe(faucet.opener);

    await faucet.grant("0xabc");
    faucet.opener.focus();
    faucet.opener.click();
    await faucet.wait(0);

    expect(faucet.dialog()?.open).toBe(true);
    expect(faucet.text("dialog h3")).toBe("We sent 0.00625 ETH");
    expect(document.activeElement).toBe(find(faucet.page, "dialog h3"));

    await faucet.close();

    expect(faucet.dialog()).toBeNull();
  });
});

describe("a claim of test coins that is refused", () => {
  useFakeClock();

  it.each([
    ["en-US", "Enter your address."],
    ["pl-PL", "Podaj adres."],
  ])("asks for the address and sends nothing without it (%s)", async (language, error) => {
    const faucet = await openedFaucet(language);

    await faucet.submit();

    expect(faucet.addressError()).toEqual({ text: error, isInvalid: true, isFocused: true });
    expect(faucet.address().getAttribute("aria-describedby")).toBe("faucet-address-error");
    expect(faucet.claims()).toEqual([]);
  });

  it.each([
    ["en-US", 429, "FAUCET_LIMIT", "Test coins can be claimed once a day."],
    ["pl-PL", 429, "FAUCET_LIMIT", "Testowe monety można pobrać raz na dobę."],
    ["en-US", 422, "VALIDATION", "Incomplete or invalid Ethereum address."],
  ])("says under the address why it was refused (%s %s %s)", async (language, status, code, error) => {
    const faucet = await sending(language);

    await faucet.refuseWith(status, code, ["address"]);

    expect(faucet.addressError()).toEqual({ text: error, isInvalid: true, isFocused: true });
    expect(faucet.button().getAttribute("aria-disabled")).toBeNull();
  });

  it.each([
    ["en-US", 503, "FAUCET_EMPTY", "The faucet is empty. Try again tomorrow."],
    ["pl-PL", 503, "FAUCET_EMPTY", "Skończyły się testowe monety. Spróbuj ponownie jutro."],
    ["en-US", 403, "BOT_CHECK", "We could not check that you are not a bot. Refresh the page."],
    ["en-US", 503, "PROVIDER_DOWN", "The Ethereum network is temporarily down. Choose another pair."],
    ["en-US", 429, "RATE_LIMITED", "Too many attempts. Try again in a minute."],
  ])("has a message of its own for a refusal (%s %s %s)", async (language, status, code, message) => {
    const faucet = await sending(language);

    await faucet.refuseWith(status, code);

    expect(faucet.text("#faucet-message")).toBe(message);
    expect(find(faucet.page, "#faucet-message").getAttribute("role")).toBe("alert");
    expect(faucet.address().getAttribute("aria-invalid")).toBe("false");
    expect(faucet.turnstile.widgets.at(-1)?.resets).toBe(1);
  });
});

describe("a claim of test coins that gets no coins", () => {
  useFakeClock();

  it("forgets a refusal when the address changes", async () => {
    const faucet = await sending("en-US");

    await faucet.refuseWith(503, "FAUCET_EMPTY");
    await faucet.write(`${ETH_ADDRESS}0`);

    expect(find(faucet.page, "#faucet-message")).toBeNull();
  });

  it("says the server is starting when there is no answer, and asks the server", async () => {
    const faucet = await sending("en-US");

    faucet.health().flush("UP");
    await faucet.wait(0);
    faucet.claim().error(new ProgressEvent("error"));
    await faucet.wait(0);

    expect(faucet.text("#faucet-message")).toBe("The server is starting, this can take up to a minute.");
    expect(faucet.health().request.method).toBe("GET");
  });

  it("keeps the focus on the button through a claim refused with a message", async () => {
    const faucet = await openedFaucet("en-US");

    await faucet.write(ETH_ADDRESS);
    faucet.button().focus();
    await faucet.submit();

    expect(faucet.button().disabled).toBe(false);

    await faucet.refuseWith(503, "FAUCET_EMPTY");

    expect(document.activeElement).toBe(faucet.button());
  });

  it("asks nothing of the server when the bot check does not answer", async () => {
    const faucet = await openedFaucet("en-US");
    const widget = faucet.turnstile.widgets.at(-1);

    widget?.options["error-callback"]();
    await faucet.write(ETH_ADDRESS);
    await faucet.submit();

    expect(faucet.text("#faucet-message")).toBe("We could not check that you are not a bot. Refresh the page.");
    expect(faucet.claims()).toEqual([]);
  });
});

describe("a claim of test BTC", () => {
  useFakeClock();

  it.each([
    [
      "en-US",
      "Your address, Bitcoin signet",
      "Get 0.0002 BTC",
      "We sent 0.0002 BTC",
      "They usually arrive in 10-20 minutes.",
      "Incomplete or invalid Bitcoin address.",
    ],
    [
      "pl-PL",
      "Twój adres, Bitcoin signet",
      "Odbierz 0.0002 BTC",
      "Wysłaliśmy 0.0002 BTC",
      "Dotrą zwykle w kilkanaście minut.",
      "Niepełny lub błędny adres Bitcoin.",
    ],
  ])("names Bitcoin, its amount, its time and its explorer (%s)", async (language, label, get, title, time, invalid) => {
    TestBed.overrideProvider(IS_BITCOIN_ON, { useValue: true });
    const faucet = await openedFaucet(language);

    await faucet.choose(faucet.asset(), "BTC");

    expect([faucet.text('label[for="faucet-address"]'), faucet.button().textContent?.trim()]).toEqual([label, get]);
    expect(faucet.address().placeholder).toBe("tb1...");

    await faucet.write("a-btc-address");
    await faucet.submit();
    await faucet.refuseWith(422, "VALIDATION", ["address"]);

    expect(faucet.addressError().text).toBe(invalid);

    await faucet.submit();
    await faucet.grant("abc", "BTC");

    expect([faucet.text("dialog h3"), faucet.text("dialog .sent p")]).toEqual([title, time]);
    expect(faucet.links()).toEqual(["https://mempool.space/signet/tx/abc"]);
  });
});
