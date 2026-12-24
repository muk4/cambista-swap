import { describe, expect, it } from "vitest";
import { fakeClipboard } from "../../testing/clipboard";
import { openExplanation } from "../../testing/explanation-page";
import { useFakeClock } from "../../testing/fake-clock";
import { config } from "../config";

const ethAddress = "0x9F2c4bA8e61d0D4f2C7a5B3e1F8c9D0a1B2c41Bd";
const solAddress = "5Hq8sJ3kLm9NpQr2sTuVwXyZ4aBcDeFgHjKmNpQtR2n";
const testAddress = "0x50214bA8e61d0D4f2C7a5B3e1F8c9D0a1B2c61fc";

const wallets = [
  { asset: "ETH", is_test: false, address: ethAddress, balance: "0.25", value_usd: "930", free: "0.2", is_low: false },
  { asset: "SOL", is_test: false, address: solAddress, balance: "0.52", value_usd: "80", free: "0.468", is_low: true },
  { asset: "ETH", is_test: true, address: testAddress, balance: "0.030000000000000000", value_usd: "110", free: null, is_low: false },
];

async function openAbout(language: string) {
  const page = await openExplanation(language, "/about");
  const [request] = page.requests();

  return { page, request: request! };
}

async function answered(language: string) {
  const { page, request } = await openAbout(language);

  request.flush(wallets);
  await page.wait(0);

  return page;
}

describe("Service wallets on About", () => {
  useFakeClock();

  it.each([
    ["en-US", "Service wallets", "Checking balances..."],
    ["pl-PL", "Portfele serwisu", "Sprawdzanie sald..."],
  ])("shows the page at once and says in a %s browser that balances are being checked", async (language, heading, checking) => {
    const { page, request } = await openAbout(language);

    expect(request.request.url).toBe(`${config.backendUrl}/wallets`);
    expect(page.texts("main h2")).toEqual([heading]);
    expect(page.text("app-service-wallets [role=status]")).toBe(checking);
    expect(page.texts("main a")).not.toEqual([]);
  });

  it("waits out a server that is waking up before giving up", async () => {
    const { page } = await openAbout("en-US");

    await page.wait(60_000);

    expect(page.text("app-service-wallets [role=status]")).toBe("Checking balances...");
    await page.wait(config.balancesTimeoutMs);
    expect(page.text("app-service-wallets [role=alert]")).toBe("Could not check balances");
  });

  it.each([
    ["en-US", "Could not check balances"],
    ["pl-PL", "Nie udało się sprawdzić sald"],
  ])("says in a %s browser that the balances could not be checked", async (language, message) => {
    const { page, request } = await openAbout(language);

    request.flush("", { status: 503, statusText: "Service Unavailable" });
    await page.wait(0);

    expect(page.text("app-service-wallets [role=alert]")).toBe(message);
    expect(page.texts("app-service-wallets li")).toEqual([]);
  });

  it.each([
    [
      "en-US",
      ["0.25 ETH", "0.52 SOL", "0.03 ETH, test wallet"],
      ["about 930 USD, free 0.2 ETH", "about 80 USD, free 0.468 SOL", "about 110 USD, examples are paid from it"],
      ["OK", "Low", "OK"],
      "Explorer",
    ],
    [
      "pl-PL",
      ["0.25 ETH", "0.52 SOL", "0.03 ETH, portfel testowy"],
      ["około 930 USD, wolne 0.2 ETH", "około 80 USD, wolne 0.468 SOL", "około 110 USD, z niego płacimy za przykłady"],
      ["OK", "Mało", "OK"],
      "Eksplorator",
    ],
  ])("shows every wallet in a %s browser", async (language, balances, worth, levels, explorer) => {
    const page = await answered(language);

    expect(page.texts("app-service-wallets h3")).toEqual(balances);
    expect(page.texts("app-service-wallets .worth")).toEqual(worth);
    expect(page.texts("app-service-wallets .level")).toEqual(levels);
    expect(page.texts("app-service-wallets code")).toEqual(["0x9F2c...41Bd", "5Hq8...tR2n", "0x5021...61fc"]);
    expect(page.texts("app-service-wallets li a")).toEqual([explorer, explorer, explorer]);
    expect(page.links("app-service-wallets li a")).toEqual([
      `https://sepolia.etherscan.io/address/${ethAddress}`,
      `https://explorer.solana.com/address/${solAddress}?cluster=devnet`,
      `https://sepolia.etherscan.io/address/${testAddress}`,
    ]);
  });

  it.each([
    ["en-US", ["Copy the ETH address", "Copy the SOL address", "Copy the ETH test wallet address"], "Address copied"],
    ["pl-PL", ["Kopiuj adres ETH", "Kopiuj adres SOL", "Kopiuj adres portfela testowego ETH"], "Skopiowano adres"],
  ])("copies the whole address in a %s browser", async (language, names, copied) => {
    const writeText = fakeClipboard();
    const page = await answered(language);
    const buttons = [...page.page.querySelectorAll<HTMLButtonElement>("app-service-wallets button")];

    expect(buttons.map((button) => button.getAttribute("aria-label"))).toEqual(names);

    buttons[2]?.click();
    await page.wait(0);

    expect(writeText).toHaveBeenCalledWith(testAddress);
    expect(page.texts("app-service-wallets [role=status]").filter(Boolean)).toEqual([copied]);
  });
});
