import { HttpTestingController, type TestRequest } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { config } from "../app/config";
import { openApp } from "./open-app";
import { reading } from "./reading";
import { find } from "./swap-form-page";

const url = `${config.backendUrl}/swaps/example`;
export const TEST_SOL = "So11111111111111111111111111111111111111112";
export const TEST_ETH = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed";

export function offered(changes: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    ...Object.fromEntries([
      ["deposit_asset", "ETH"],
      ["payout_asset", "SOL"],
      ["deposit_amount", "0.00125"],
      ["payout_amount", "0.024"],
      ["usd", "2"],
      ["payout_address", TEST_SOL],
      ["refund_address", TEST_ETH],
      ["shortage", false],
      ["down_network", null],
    ]),
    ...changes,
  };
}

export async function openExample(browserLanguage: string) {
  const app = await openApp(browserLanguage, "/example");
  const { text, texts } = reading(app.page);

  async function question(): Promise<TestRequest> {
    await app.wait(0);

    return TestBed.inject(HttpTestingController).expectOne((request) => request.url === url && request.method === "GET");
  }

  async function answer(changes: Record<string, unknown> = {}): Promise<void> {
    (await question()).flush(offered(changes));
    await app.wait(0);
  }

  async function submit(): Promise<TestRequest[]> {
    find<HTMLButtonElement>(app.page, "button[type=submit]").click();
    await app.wait(0);

    return TestBed.inject(HttpTestingController).match((request) => request.url === url && request.method === "POST");
  }

  function fields(): string[] {
    return [...app.page.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>("main input, main textarea")].map((field) => field.value);
  }

  return { ...app, text, texts, question, answer, submit, fields };
}
