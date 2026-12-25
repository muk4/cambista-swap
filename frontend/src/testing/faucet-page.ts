import { HttpTestingController, type TestRequest } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { config } from "../app/config";
import { type FormPage, find, startedForm, write } from "./swap-form-page";

export const ETH_ADDRESS = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed";
const AMOUNTS = Object.fromEntries([
  ["ETH", "0.00625"],
  ["SOL", "0.125"],
  ["BTC", "0.0002"],
]) as Record<string, string>;
const FAUCET_URL = `${config.backendUrl}/faucet`;

export interface FaucetPage extends FormPage {
  opener: HTMLButtonElement;
  dialog(): HTMLDialogElement | null;
  text(selector: string): string;
  asset(): HTMLSelectElement;
  address(): HTMLTextAreaElement;
  button(): HTMLButtonElement;
  write(text: string): Promise<void>;
  submit(): Promise<void>;
  close(): Promise<void>;
  claims(): TestRequest[];
  claim(): TestRequest;
  grant(txHash: string | null, asset?: string): Promise<void>;
  refuseWith(status: number, code: string, fields?: string[]): Promise<void>;
  links(): string[];
  addressError(): { text: string; isInvalid: boolean; isFocused: boolean };
}

function filling(form: FormPage) {
  function text(selector: string): string {
    return find(form.page, selector)?.textContent?.trim() ?? "";
  }

  function address(): HTMLTextAreaElement {
    return find<HTMLTextAreaElement>(form.page, "#faucet-address");
  }

  function button(): HTMLButtonElement {
    return find<HTMLButtonElement>(form.page, "app-faucet-claim .primary");
  }

  return {
    dialog: () => find<HTMLDialogElement>(form.page, "dialog"),
    text,
    asset: () => find<HTMLSelectElement>(form.page, "#faucet-asset"),
    address,
    button,
    write: (value: string) => write(form, address(), value),
    async close() {
      find<HTMLButtonElement>(form.page, "dialog .close").click();
      await form.wait(0);
    },
    async submit() {
      button().click();
      await form.wait(0);
    },
    links: () => [...form.page.querySelectorAll<HTMLAnchorElement>("dialog a")].map((link) => link.href),
    addressError: () => ({
      text: text("#faucet-address-error"),
      isInvalid: address().getAttribute("aria-invalid") === "true",
      isFocused: document.activeElement === address(),
    }),
  };
}

function claiming(form: FormPage) {
  function claims(): TestRequest[] {
    return TestBed.inject(HttpTestingController).match((request) => request.method === "POST" && request.url === FAUCET_URL);
  }

  function claim(): TestRequest {
    return TestBed.inject(HttpTestingController).expectOne((request) => request.method === "POST" && request.url === FAUCET_URL);
  }

  return {
    claims,
    claim,
    async grant(txHash: string | null, asset = "ETH") {
      const grant = Object.fromEntries([
        ["asset", asset],
        ["amount", AMOUNTS[asset]],
        ["tx_hash", txHash],
      ]);

      claim().flush(grant, { status: 201, statusText: "Created" });
      await form.wait(0);
    },
    async refuseWith(status: number, code: string, fields: string[] = []) {
      claim().flush({ code, fields, params: {} }, { status, statusText: "Refused" });
      await form.wait(0);
    },
  };
}

export async function openedFaucet(browserLanguage: string): Promise<FaucetPage> {
  const form = await startedForm(browserLanguage);
  const opener = find<HTMLButtonElement>(form.page, "app-faucet button");

  opener.click();
  await form.wait(0);
  TestBed.inject(HttpTestingController)
    .expectOne((request) => request.method === "GET" && request.url === FAUCET_URL)
    .flush({ amounts: AMOUNTS });
  await form.wait(0);

  return { ...form, opener, ...filling(form), ...claiming(form) };
}
