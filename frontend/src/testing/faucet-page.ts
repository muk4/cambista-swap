import { HttpTestingController, type TestRequest } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { config } from "../app/config";
import { type FormPage, find, startedForm } from "./swap-form-page";

export const ETH_ADDRESS = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed";
const AMOUNTS = Object.fromEntries([
  ["ETH", "0.00625"],
  ["SOL", "0.125"],
]);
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

async function closeDialog(form: FormPage): Promise<void> {
  find<HTMLButtonElement>(form.page, "dialog .close").click();
  await form.wait(0);
}

export async function openedFaucet(browserLanguage: string): Promise<FaucetPage> {
  const form = await startedForm(browserLanguage);
  const http = TestBed.inject(HttpTestingController);
  const opener = find<HTMLButtonElement>(form.page, "app-faucet button");

  opener.click();
  await form.wait(0);
  http.expectOne((request) => request.method === "GET" && request.url === FAUCET_URL).flush({ amounts: AMOUNTS });
  await form.wait(0);

  function text(selector: string): string {
    return find(form.page, selector)?.textContent?.trim() ?? "";
  }

  function address(): HTMLTextAreaElement {
    return find<HTMLTextAreaElement>(form.page, "#faucet-address");
  }

  function claims(): TestRequest[] {
    return http.match((request) => request.method === "POST" && request.url === FAUCET_URL);
  }

  function claim(): TestRequest {
    return http.expectOne((request) => request.method === "POST" && request.url === FAUCET_URL);
  }

  function button(): HTMLButtonElement {
    return find<HTMLButtonElement>(form.page, "app-faucet-claim .primary");
  }

  return {
    ...form,
    opener,
    dialog: () => find<HTMLDialogElement>(form.page, "dialog"),
    text,
    asset: () => find<HTMLSelectElement>(form.page, "#faucet-asset"),
    address,
    button,
    claims,
    claim,
    async write(value: string) {
      address().value = value;
      address().dispatchEvent(new Event("input"));
      await form.wait(0);
    },
    close: () => closeDialog(form),
    async submit() {
      button().click();
      await form.wait(0);
    },
    async grant(txHash: string | null, asset = "ETH") {
      const grant = Object.fromEntries([
        ["asset", asset],
        ["amount", "0.00625"],
        ["tx_hash", txHash],
      ]);

      claim().flush(grant, { status: 201, statusText: "Created" });
      await form.wait(0);
    },
    async refuseWith(status: number, code: string, fields: string[] = []) {
      claim().flush({ code, fields, params: {} }, { status, statusText: "Refused" });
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
