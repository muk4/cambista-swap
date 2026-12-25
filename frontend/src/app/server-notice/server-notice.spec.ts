import { HttpTestingController, type TestRequest } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { describe, expect, it } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { openApp } from "../../testing/open-app";
import { config } from "../config";
import { Texts } from "../texts/texts";

const notice = "The server is starting, this can take up to a minute.";

function healthRequest(): TestRequest {
  return TestBed.inject(HttpTestingController).expectOne(`${config.backendUrl}/health`);
}

function margins(region: HTMLElement): string[] {
  return [region.parentElement as HTMLElement, region].map((element) => getComputedStyle(element).marginTop);
}

describe("server notice", () => {
  useFakeClock();

  it("is not shown when the server answers quickly", async () => {
    const { page, wait } = await openApp("en-US");

    healthRequest().flush("OK");
    await wait(config.serverStartingNoticeAfterMs);

    expect(page.textContent).not.toContain(notice);
  });

  it("is shown in the chosen language while there is no answer, until there is one", async () => {
    const { fixture, page, wait } = await openApp("en-US");
    const request = healthRequest();

    await wait(config.serverStartingNoticeAfterMs);
    expect(page.textContent).toContain(notice);

    TestBed.inject(Texts).use("pl");
    fixture.detectChanges();
    expect(page.textContent).toContain("Serwer się uruchamia, to potrwa do minuty.");

    request.flush("OK");
    fixture.detectChanges();
    expect(page.querySelector("app-server-notice")?.textContent?.trim()).toBe("");
  });

  it("goes away on its own once a later request succeeds", async () => {
    const { page, wait } = await openApp("en-US");

    healthRequest().error(new ProgressEvent("error"));
    await wait(0);
    expect(page.textContent).toContain(notice);

    await wait(config.serverRetryDelayMs);
    healthRequest().flush("DOWN", { status: 503, statusText: "Service Unavailable" });
    await wait(config.serverRetryDelayMs);
    healthRequest().flush("OK");
    await wait(0);

    expect(page.textContent).not.toContain(notice);
  });

  it("announces the notice through a live region that exists before the text does", async () => {
    const { page, wait } = await openApp("en-US");
    const region = page.querySelector('[role="status"]');

    expect(region?.textContent?.trim()).toBe("");

    await wait(config.serverStartingNoticeAfterMs);

    expect(region?.textContent?.trim()).toBe(notice);
  });

  it("asks again when a request hangs", async () => {
    const { wait } = await openApp("en-US");
    const hanging = healthRequest();

    await wait(config.serverRequestTimeoutMs + config.serverRetryDelayMs);

    expect(hanging.cancelled).toBe(true);
    healthRequest().flush("OK");
  });
});

describe("the room of the server notice", () => {
  useFakeClock();

  it("takes none while it has nothing to say", async () => {
    const { page, wait } = await openApp("en-US");
    const region = page.querySelector('[role="status"]') as HTMLElement;

    expect(margins(region)).not.toContain("0.75rem");

    await wait(config.serverStartingNoticeAfterMs);

    expect(margins(region)).toContain("0.75rem");
  });
});
