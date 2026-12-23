import { HttpTestingController, type TestRequest } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { Router } from "@angular/router";
import { config } from "../app/config";
import { type FormPage, find, startedForm } from "./swap-form-page";

export const ETH_ADDRESS = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed";
export const SOL_ADDRESS = "So11111111111111111111111111111111111111112";

export interface OrderPage extends FormPage {
  payoutAddress: HTMLTextAreaElement;
  refundAddress: HTMLTextAreaElement;
  confirmation: HTMLInputElement;
  button: HTMLButtonElement;
  write(field: HTMLTextAreaElement, text: string): Promise<void>;
  fill(): Promise<void>;
  submit(): Promise<void>;
  posts(): TestRequest[];
  errorUnder(id: string): string;
  message(): string;
  labelOf(field: Element): string;
  url(): string;
  refuseWith(request: TestRequest, status: number, code: string, fields?: string[], params?: Record<string, string>): Promise<void>;
}

function ordering(form: FormPage) {
  const payoutAddress = find<HTMLTextAreaElement>(form.page, "#payout-address");
  const refundAddress = find<HTMLTextAreaElement>(form.page, "#refund-address");
  const confirmation = find<HTMLInputElement>(form.page, "#network-confirmed");
  const button = find<HTMLButtonElement>(form.page, "app-swap-order button[type=submit]");

  async function write(field: HTMLTextAreaElement, text: string): Promise<void> {
    field.value = text;
    field.dispatchEvent(new Event("input"));
    await form.wait(0);
  }

  async function submit(): Promise<void> {
    button.click();
    await form.wait(0);
  }

  async function fill(): Promise<void> {
    await write(payoutAddress, SOL_ADDRESS);
    await write(refundAddress, ETH_ADDRESS);
    confirmation.click();
    await form.wait(0);
  }

  return { payoutAddress, refundAddress, confirmation, button, write, submit, fill };
}

function reading(form: FormPage) {
  return {
    posts: () => TestBed.inject(HttpTestingController).match(`${config.backendUrl}/swaps`),
    errorUnder: (id: string) => find(form.page, `#${id}-error`)?.textContent?.trim() ?? "",
    message: () => find(form.page, "#order-message")?.textContent?.trim() ?? "",
    labelOf: (field: Element) => find(form.page, `label[for="${field.id}"]`).textContent?.trim() ?? "",
    url: () => TestBed.inject(Router).url,
    async refuseWith(request: TestRequest, status: number, code: string, fields: string[] = [], params: Record<string, string> = {}) {
      request.flush({ code, fields, params }, { status, statusText: "Refused" });
      await form.wait(0);
    },
  };
}

export async function orderPage(browserLanguage: string): Promise<OrderPage> {
  const form = await startedForm(browserLanguage);

  return { ...form, ...ordering(form), ...reading(form) };
}
