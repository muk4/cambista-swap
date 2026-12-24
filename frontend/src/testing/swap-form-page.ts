import { HttpTestingController, type TestRequest } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { config } from "../app/config";
import { type OpenApp, openApp } from "./open-app";

const limitParams = Object.fromEntries([
  ["minimum", "0.00132"],
  ["maximum", "0.03299"],
  ["minimum_usd", "2"],
  ["maximum_usd", "50"],
]);

export function quoteBody(depositAmount: string, payoutAmount: string): Record<string, string> {
  return {
    ...limitParams,
    ...Object.fromEntries([
      ["deposit_amount", depositAmount],
      ["payout_amount", payoutAmount],
    ]),
    rate: "24",
    fee: "0.03",
  };
}

export interface FormPage extends OpenApp {
  amount: HTMLInputElement;
  payout: HTMLInputElement;
  deposit: HTMLSelectElement;
  paid: HTMLSelectElement;
  limits(): string;
  isRejected(): boolean;
  rates(): string[];
  pending(): TestRequest[];
  health(): TestRequest;
  question(): Promise<TestRequest>;
  answer(request: TestRequest, body: Record<string, unknown>): Promise<void>;
  refuse(request: TestRequest): Promise<void>;
  refuseShape(request: TestRequest): Promise<void>;
  start(): Promise<void>;
  type(text: string): Promise<void>;
  choose(select: HTMLSelectElement, asset: string): Promise<void>;
  chooseRate(label: string): Promise<void>;
}

export function find<Found extends Element>(page: HTMLElement, selector: string): Found {
  return page.querySelector(selector) as Found;
}

export async function write(app: OpenApp, field: HTMLInputElement | HTMLTextAreaElement, text: string): Promise<void> {
  field.value = text;
  field.dispatchEvent(new Event("input"));
  await app.wait(0);
}

function quoteRequests(): TestRequest[] {
  return TestBed.inject(HttpTestingController).match((request) => request.url === `${config.backendUrl}/quote`);
}

function rateButtons(page: HTMLElement): HTMLElement[] {
  return [...page.querySelectorAll<HTMLElement>("p-togglebutton")];
}

function healthRequest(): TestRequest {
  return TestBed.inject(HttpTestingController).expectOne(`${config.backendUrl}/health`);
}

function reading(page: HTMLElement) {
  return {
    limits: () => find(page, "#amount-limits")?.textContent?.trim() ?? "",
    isRejected: () => find(page, "#amount-limits")?.classList.contains("rejected") ?? false,
    rates: () => rateButtons(page).map((button) => button.textContent?.trim() ?? ""),
    pending: quoteRequests,
    health: healthRequest,
  };
}

function answering(app: OpenApp) {
  async function question(): Promise<TestRequest> {
    await app.wait(0);

    return TestBed.inject(HttpTestingController).expectOne((request) => request.url === `${config.backendUrl}/quote`);
  }

  async function answer(request: TestRequest, body: Record<string, unknown>): Promise<void> {
    request.flush(body);
    await app.wait(0);
  }

  async function refuseWith(request: TestRequest, params: Record<string, string>): Promise<void> {
    request.flush({ code: "VALIDATION", fields: ["amount"], params }, { status: 422, statusText: "Unprocessable Content" });
    await app.wait(0);
  }

  function refuse(request: TestRequest): Promise<void> {
    return refuseWith(request, limitParams);
  }

  function refuseShape(request: TestRequest): Promise<void> {
    return refuseWith(request, {});
  }

  async function start(): Promise<void> {
    await answer(await question(), quoteBody("0.0053", "0.127943"));
    await answer(await question(), quoteBody("0.0053", "0.127943"));
  }

  return { question, answer, refuse, refuseShape, start };
}

function acting(app: OpenApp) {
  function type(text: string): Promise<void> {
    return write(app, find<HTMLInputElement>(app.page, "#amount"), text);
  }

  async function choose(select: HTMLSelectElement, asset: string): Promise<void> {
    select.value = asset;
    select.dispatchEvent(new Event("change"));
    await app.wait(0);
  }

  async function chooseRate(label: string): Promise<void> {
    rateButtons(app.page)
      .find((button) => button.textContent?.trim() === label)
      ?.click();
    await app.wait(0);
  }

  return { type, choose, chooseRate };
}

export async function openForm(browserLanguage: string): Promise<FormPage> {
  const app = await openApp(browserLanguage);

  return {
    ...app,
    ...reading(app.page),
    ...answering(app),
    ...acting(app),
    amount: find(app.page, "#amount"),
    payout: find(app.page, "#payout"),
    deposit: find(app.page, "#deposit-asset"),
    paid: find(app.page, "#payout-asset"),
  };
}

export async function startedForm(browserLanguage: string): Promise<FormPage> {
  const form = await openForm(browserLanguage);

  await form.start();

  return form;
}
