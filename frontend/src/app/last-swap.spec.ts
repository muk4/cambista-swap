import { HttpTestingController } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { Router } from "@angular/router";
import { describe, expect, it, vi } from "vitest";
import { useFakeClock } from "../testing/fake-clock";
import { type OpenApp, openApp } from "../testing/open-app";
import { orderPage } from "../testing/swap-order-page";
import { ID, openSwap, type SwapPageUnderTest, swapBody } from "../testing/swap-page";
import { config } from "./config";
import { LastSwap } from "./last-swap";

const OTHER_ID = "0b5a7c1e-2222-4e4e-8c8c-123456789abc";
const UNKNOWN = { code: "NOT_FOUND", fields: [], params: {} };

async function reopen(language = "en-US"): Promise<OpenApp> {
  TestBed.resetTestingModule();

  return await openApp(language);
}

async function visit(): Promise<SwapPageUnderTest> {
  TestBed.resetTestingModule();

  return await openSwap("en-US");
}

function returnLink(app: OpenApp): HTMLAnchorElement | null {
  return app.page.querySelector("app-return-link a");
}

function block(): never {
  throw new DOMException("The operation is insecure.", "SecurityError");
}

function refuseToStore(): void {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(block);
}

async function create(language = "en-US", id = ID) {
  TestBed.resetTestingModule();
  const order = await orderPage(language);

  await order.fill();
  await order.submit();
  order.posts()[0]?.flush(swapBody({ id }));
  await order.wait(0);

  return order;
}

async function goHome(app: OpenApp): Promise<void> {
  await TestBed.inject(Router).navigateByUrl("/");
  await app.wait(0);
}

async function createAndGoHome(): Promise<OpenApp> {
  const order = await create();

  expect(TestBed.inject(Router).url).toBe(`/swap/${ID}`);
  await goHome(order);

  return order;
}

describe("return to the last swap", () => {
  useFakeClock();

  it("is not offered to someone who has not created a swap", async () => {
    const app = await openApp("en-US");

    expect(app.page.querySelector("app-return-link")).not.toBeNull();
    expect(returnLink(app)).toBeNull();
  });

  it.each([
    ["en-US", "Return to your last swap"],
    ["pl-PL", "Wróć do ostatniego swapu"],
  ])("leads to the swap created with the button, also with nothing deposited (%s)", async (language, label) => {
    await create(language);

    const app = await reopen(language);
    const link = returnLink(app) as HTMLAnchorElement;

    expect([link.textContent?.trim(), link.getAttribute("href")]).toEqual([label, `/swap/${ID}`]);
    expect(link.compareDocumentPosition(app.page.querySelector("h1") as Element)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("stays after the form is opened again and again", async () => {
    await create();

    await reopen();
    const app = await reopen();

    expect(returnLink(app)?.getAttribute("href")).toBe(`/swap/${ID}`);
  });

  it("leads to the newest of the created swaps", async () => {
    await create("en-US", OTHER_ID);
    const order = await create();

    await goHome(order);

    expect(returnLink(order)?.getAttribute("href")).toBe(`/swap/${ID}`);
  });

  it("opens the swap and takes the focus along", async () => {
    await create();
    const app = await reopen();
    const link = returnLink(app) as HTMLAnchorElement;

    link.focus();
    link.click();
    await app.wait(0);

    expect(TestBed.inject(Router).url).toBe(`/swap/${ID}`);
    expect(document.activeElement).toBe(app.page.querySelector("main"));
  });

  it("shows a swap created meanwhile in another tab", async () => {
    const app = await openApp("en-US");

    localStorage.setItem("last-swap", OTHER_ID);
    window.dispatchEvent(new StorageEvent("storage"));
    await app.wait(0);

    expect(returnLink(app)?.getAttribute("href")).toBe(`/swap/${OTHER_ID}`);
  });
});

describe("return to the last swap after visiting somebody else's", () => {
  useFakeClock();

  it("still leads to the swap created here", async () => {
    await create("en-US", OTHER_ID);
    const other = await visit();

    await other.answer();
    const app = await reopen();

    expect(returnLink(app)?.getAttribute("href")).toBe(`/swap/${OTHER_ID}`);
  });

  it("is not offered when nothing was created here", async () => {
    const other = await openSwap("en-US");

    await other.answer();
    const app = await reopen();

    expect(returnLink(app)).toBeNull();
  });
});

describe("return to a swap the server no longer knows", () => {
  useFakeClock();

  it("is forgotten once the server says there is no such swap", async () => {
    await create();
    const swap = await visit();

    await swap.refuseUnknown();
    await goHome(swap);

    expect(returnLink(swap)).toBeNull();
    expect(localStorage.getItem("last-swap")).toBeNull();
  });

  it("is kept when another, unknown link is opened", async () => {
    await create("en-US", OTHER_ID);
    const swap = await visit();

    await swap.refuseUnknown();
    await goHome(swap);

    expect(returnLink(swap)?.getAttribute("href")).toBe(`/swap/${OTHER_ID}`);
  });

  it.each([
    ["a plain page not found, not from the service", 404, "<h1>Not Found</h1>"],
    ["a server error", 500, null],
  ])("is kept after %s", async (_answer, status, body) => {
    await create();
    const swap = await visit();
    const request = await swap.request(`/swaps/${ID}`);

    request.flush(body, { status, statusText: "Refused" });
    await swap.wait(config.serverRetryDelayMs);
    await goHome(swap);

    expect(returnLink(swap)?.getAttribute("href")).toBe(`/swap/${ID}`);
  });
});

describe("return to the last swap when the browser does not store", () => {
  useFakeClock();

  it.each([
    ["is blocked altogether", ["getItem", "removeItem"] as const],
    ["is full and still holds an older swap", [] as const],
  ])("works for as long as the page is open when the storage %s", async (_storage, alsoBlocked) => {
    localStorage.setItem("last-swap", OTHER_ID);

    for (const method of alsoBlocked) {
      vi.spyOn(Storage.prototype, method).mockImplementation(block);
    }

    refuseToStore();
    const app = await createAndGoHome();

    expect(returnLink(app)?.getAttribute("href")).toBe(`/swap/${ID}`);
  });

  it("gives way to a newer swap once the storage works again", async () => {
    const refusal = vi.spyOn(Storage.prototype, "setItem").mockImplementation(block);

    await openApp("en-US");
    const lastSwap = TestBed.inject(LastSwap);

    lastSwap.remember(OTHER_ID);
    refusal.mockRestore();
    lastSwap.remember(ID);

    expect(lastSwap.read()).toBe(ID);
  });

  it("forgets an unknown swap that was only held in the page", async () => {
    refuseToStore();
    const order = await create();
    const request = TestBed.inject(HttpTestingController).expectOne(`${config.backendUrl}/swaps/${ID}`);

    request.flush(UNKNOWN, { status: 404, statusText: "Not Found" });
    await goHome(order);

    expect(returnLink(order)).toBeNull();
  });

  it("shows no link and no error when reading is blocked", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(block);

    const app = await openApp("en-US");

    expect(returnLink(app)).toBeNull();
    expect(app.page.querySelector("h1")?.textContent).toBe("New swap");
  });
});
