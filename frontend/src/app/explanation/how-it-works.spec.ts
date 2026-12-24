import { describe, expect, it, vi } from "vitest";
import { openExplanation } from "../../testing/explanation-page";
import { useFakeClock } from "../../testing/fake-clock";

function placeTestNetworkLower(this: Element): DOMRect {
  return new DOMRect(0, this.id === "test-network" ? 500 : 0);
}

describe("How it works", () => {
  useFakeClock();

  it("describes the swap and what happens when something goes wrong", async () => {
    const page = await openExplanation("en-US", "/how-it-works");

    expect(page.text("main h1")).toBe("How it works");
    expect(page.texts("main .swap-steps li")).toEqual([
      "You pick the coins and enter two addresses: one for the payout and one for a possible refund.",
      "You send test coins to the address of the swap.",
      "The network confirms the deposit. It takes from under a minute to a few minutes.",
      "The exchanged coins arrive at your payout address.",
    ]);
    expect(page.texts("main h2")).toEqual(["When something goes wrong", "Set your wallet to a test network"]);
    expect(page.text("main .refunds")).toBe("A wrong amount or a deposit after the deadline goes back to the refund address, minus the network fee.");
  });

  it("explains the test network setup for ETH and SOL, with the Phantom steps open", async () => {
    const page = await openExplanation("en-US", "/how-it-works");
    const wallets = [...page.page.querySelectorAll<HTMLDetailsElement>("main details")];

    expect(page.texts("main summary")).toEqual(["ETH and SOL, Phantom wallet", "ETH, MetaMask wallet"]);
    expect(wallets.map((wallet) => wallet.open)).toEqual([true, false]);
    expect(page.texts("main details:nth-of-type(1) li")).toEqual([
      "Select your profile avatar in the upper left, open Settings, then Developer Settings.",
      "Turn on Testnet Mode.",
      "For Solana choose Solana Devnet, for Ethereum choose Sepolia.",
      "Copy your address.",
    ]);
    expect(page.texts("main details:nth-of-type(2) li")).toEqual([
      "In the browser extension, open the menu in the top right corner and select Networks.",
      "At the bottom of the list, turn on Show test networks.",
      "Select Sepolia.",
      "Copy your address.",
    ]);
    expect(page.text("main .warning")).toBe("We will never ask for your wallet key or recovery words.");
  });

  it("links to the official pages with free test coins", async () => {
    const page = await openExplanation("en-US", "/how-it-works");

    expect(page.text("main .coins")).toBe("Free test coins: Sepolia ETH faucets on ethereum.org, devnet SOL from the Solana Faucet.");
    expect(page.links("main .coins a")).toEqual(["https://ethereum.org/developers/docs/networks/#sepolia", "https://faucet.solana.com/"]);
  });
});

describe("How it works in Polish", () => {
  useFakeClock();

  it("is in Polish in a Polish browser", async () => {
    const page = await openExplanation("pl-PL", "/how-it-works");

    expect(page.text("main h1")).toBe("Jak to działa");
    expect(page.texts("main .swap-steps li")).toEqual([
      "Wybierasz monety i podajesz dwa adresy: do wypłaty i do ewentualnego zwrotu.",
      "Wysyłasz testowe monety na adres swapu.",
      "Sieć potwierdza wpłatę. Trwa to od kilkudziesięciu sekund do kilku minut.",
      "Wymienione monety trafiają na Twój adres wypłaty.",
    ]);
    expect(page.texts("main h2")).toEqual(["Gdy coś pójdzie nie tak", "Ustaw portfel na sieć testową"]);
    expect(page.text("main .refunds")).toBe("Zła kwota albo wpłata po terminie wraca na adres zwrotu, minus opłata sieciowa.");
  });

  it("explains the test network setup in Polish in a Polish browser", async () => {
    const page = await openExplanation("pl-PL", "/how-it-works");

    expect(page.texts("main summary")).toEqual(["ETH i SOL, portfel Phantom", "ETH, portfel MetaMask"]);
    expect(page.texts("main details:nth-of-type(1) li")).toEqual([
      "Wybierz swój awatar w lewym górnym rogu, otwórz Settings, potem Developer Settings.",
      "Włącz Testnet Mode.",
      "Dla Solany wybierz Solana Devnet, dla Ethereum Sepolia.",
      "Skopiuj swój adres.",
    ]);
    expect(page.texts("main details:nth-of-type(2) li")).toEqual([
      "W rozszerzeniu przeglądarki otwórz menu w prawym górnym rogu i wybierz Networks.",
      "Na dole listy włącz Show test networks.",
      "Wybierz Sepolia.",
      "Skopiuj swój adres.",
    ]);
    expect(page.text("main .coins")).toBe("Darmowe monety testowe: krany Sepolia ETH na ethereum.org, devnet SOL z Solana Faucet.");
    expect(page.text("main .warning")).toBe("Nigdy nie poprosimy o klucz ani słowa odzyskiwania portfela.");
  });
});

describe("Getting to How it works", () => {
  useFakeClock();

  it("opens without asking the server, so also while it is asleep or unreachable", async () => {
    const page = await openExplanation("en-US", "/how-it-works");

    expect(page.requests()).toEqual([]);
    expect(page.texts("main summary")).toHaveLength(2);
  });

  it("scrolls to the test network instructions when the address points at them", async () => {
    const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);

    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(placeTestNetworkLower);

    const page = await openExplanation("en-US", "/how-it-works#test-network");

    expect(scroll.mock.calls).toEqual([[{ left: 0, top: 500 }]]);
    expect(page.text("#test-network")).toBe("Set your wallet to a test network");
  });

  it("stays at the top when the address points at nothing", async () => {
    const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);

    await openExplanation("en-US", "/how-it-works");

    expect(scroll).not.toHaveBeenCalled();
  });

  it.each([
    ["en-US", "How to set it up?"],
    ["pl-PL", "Jak ustawić?"],
  ])("is linked from the form in a %s browser, in a new tab so the form keeps what was typed", async (language, label) => {
    const page = await openExplanation(language, "/");

    expect(page.text(".confirmation a")).toBe(label);
    expect(page.links(".confirmation a")).toEqual(["/how-it-works#test-network"]);
    expect(page.page.querySelector(".confirmation a")?.getAttribute("target")).toBe("_blank");
  });
});
