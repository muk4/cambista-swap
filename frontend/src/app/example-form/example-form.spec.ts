import { TestBed } from "@angular/core/testing";
import { Router } from "@angular/router";
import { describe, expect, it, vi } from "vitest";
import { offered, openExample, TEST_ETH, TEST_SOL } from "../../testing/example-page";
import { useFakeClock } from "../../testing/fake-clock";
import { openApp } from "../../testing/open-app";
import { reading } from "../../testing/reading";
import { find } from "../../testing/swap-form-page";
import { ID, swapBody } from "../../testing/swap-page";

describe("the example swap form", () => {
  useFakeClock();

  it("is filled in with about 2 USD of ETH for SOL and the test wallets, and only the rate type can be changed", async () => {
    const example = await openExample("en-US");

    await example.answer();

    expect(example.texts("main h1")).toEqual(["New swap"]);
    expect(example.texts(".example-note > *")).toEqual([
      "This is an example, you do not need a wallet",
      'We have entered the addresses of our test wallets. Click "Create swap" and we will send the deposit for you.',
      "Enter your own details",
    ]);
    expect(example.texts("main label")).toEqual(["You send", "You get", "Payout address, Solana devnet", "Refund address, Ethereum Sepolia"]);
    expect(example.fields()).toEqual(["0.00125", "≈ 0.024", TEST_SOL, TEST_ETH]);
    expect(example.texts(".asset")).toEqual(["ETH", "SOL"]);
    expect(example.texts(".hint")).toEqual(["About 2 USD", "SOL test wallet", "ETH test wallet"]);
    expect([...example.page.querySelectorAll<HTMLInputElement>("main input, main textarea")].filter((field) => !field.readOnly)).toEqual([]);
    expect(example.page.querySelector("main select, main input[type=checkbox], app-faucet")).toBeNull();
    expect(example.text("app-header nav [aria-current=page]")).toBe("Swap");
  });

  it("describes every field that cannot be changed to a screen reader", async () => {
    const example = await openExample("en-US");

    await example.answer();

    const described = [...example.page.querySelectorAll("main [readonly]")].map((field) =>
      (field.getAttribute("aria-describedby") ?? "").split(" ").map((id) => example.text(`#${id}`)),
    );

    expect(described).toEqual([["ETH", "About 2 USD"], ["SOL"], ["SOL test wallet"], ["ETH test wallet"]]);
  });

  it("is in Polish in a Polish browser", async () => {
    const example = await openExample("pl-PL");

    await example.answer();

    expect(example.texts(".example-note > *")).toEqual([
      "To przykład, nie potrzebujesz portfela",
      "Wpisaliśmy adresy portfeli testowych. Kliknij „Utwórz swap”, a wpłatę wyślemy za Ciebie.",
      "Wpisz własne dane",
    ]);
    expect(example.texts(".hint")).toEqual(["Około 2 USD", "Portfel testowy SOL", "Portfel testowy ETH"]);
    expect(example.texts("main button[type=submit]")).toEqual(["Utwórz swap"]);
  });

  it("goes back to the normal form with Enter your own details", async () => {
    const example = await openExample("en-US");

    await example.answer();
    find<HTMLAnchorElement>(example.page, ".example-note a").click();
    await vi.waitFor(() => expect(TestBed.inject(Router).url).toBe("/"));
    await example.wait(0);
    expect(example.page.querySelector("#amount")).not.toBeNull();
  });
});

describe("creating the example swap", () => {
  useFakeClock();

  it("asks again for the chosen rate type and creates the swap with nothing but it and the bot check token", async () => {
    const example = await openExample("en-US");

    await example.answer();
    [...example.page.querySelectorAll<HTMLElement>("p-togglebutton")][1]?.click();
    const fixed = await example.question();

    expect(fixed.request.params.get("rate_type")).toBe("fixed");
    fixed.flush(offered());
    await example.wait(0);
    expect(example.fields()[1]).toBe("0.024");

    const [post] = await example.submit();

    expect(post?.request.body).toEqual(
      Object.fromEntries([
        ["rate_type", "fixed"],
        ["turnstile_token", "token-1"],
      ]),
    );
    expect(await example.submit()).toEqual([]);
    post?.flush(swapBody());
    await vi.waitFor(() => expect(TestBed.inject(Router).url).toBe(`/swap/${ID}`));
  });

  it.each([
    ["en-US", "Today's examples are used up. Try again tomorrow."],
    ["pl-PL", "Dzisiejsze przykłady się skończyły. Spróbuj ponownie jutro."],
  ])("says that the examples are used up, and can be tried again (%s)", async (language, message) => {
    const example = await openExample(language);

    await example.answer();
    const [post] = await example.submit();

    post?.flush({ code: "EXAMPLE_LIMIT", fields: [], params: {} }, { status: 429, statusText: "Too Many Requests" });
    await example.wait(0);

    expect(example.texts("main .message")).toEqual([message]);
    expect(example.turnstile.widgets[0]?.resets).toBe(1);
    expect(find<HTMLButtonElement>(example.page, "button[type=submit]").getAttribute("aria-disabled")).toBeNull();
  });

  it.each([
    [Object.fromEntries([["down_network", "SOL"]]), "The Solana network is temporarily down. Choose another pair."],
    [{ shortage: true }, "We are out of SOL for now. Choose another pair."],
  ])("says before the click why an example cannot be run (%o)", async (changes, message) => {
    const example = await openExample("en-US");

    await example.answer(changes);

    expect(example.texts("main .message")).toEqual([message]);
  });
});

describe("an example swap that is being sent", () => {
  useFakeClock();

  it("keeps the focus on the button while it sends and after the refusal", async () => {
    const example = await openExample("en-US");

    await example.answer();

    const button = find<HTMLButtonElement>(example.page, "button[type=submit]");

    button.focus();
    const [post] = await example.submit();

    expect([button.disabled, button.getAttribute("aria-disabled")]).toEqual([false, "true"]);

    post?.flush({ code: "SWAP_LIMIT", fields: [], params: {} }, { status: 503, statusText: "Service Unavailable" });
    await example.wait(0);

    expect(button.getAttribute("aria-disabled")).toBeNull();
    expect(document.activeElement).toBe(button);
  });

  it("is not created again when the form is submitted once more", async () => {
    const example = await openExample("en-US");

    await example.answer();
    const first = await example.submit();

    find<HTMLFormElement>(example.page, "form").requestSubmit();
    const second = await example.submit();

    expect([first.length, second.length]).toEqual([1, 0]);
  });
});

describe("Show me an example", () => {
  useFakeClock();

  it.each([
    ["en-US", "/", "main .example", "No wallet? Show me an example"],
    ["pl-PL", "/", "main .example", "Nie masz portfela? Pokaż na przykładzie"],
    ["en-US", "/how-it-works", "main a.example", "Show me an example"],
    ["pl-PL", "/how-it-works", "main a.example", "Pokaż na przykładzie"],
  ])("leads to the filled-in form from next to the form and from How it works (%s %s)", async (language, path, selector, label) => {
    const app = await openApp(language, path);
    const shown = find<HTMLElement>(app.page, selector);

    expect(reading(app.page).text(selector)).toBe(label);
    (shown.querySelector("a") ?? shown).click();
    await vi.waitFor(() => expect(TestBed.inject(Router).url).toBe("/example"));
  });
});
