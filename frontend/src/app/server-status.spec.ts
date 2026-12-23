import { HttpTestingController } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { describe, expect, it, vi } from "vitest";
import { useFakeClock } from "../testing/fake-clock";
import { openApp } from "../testing/open-app";
import { config } from "./config";
import { ServerStatus } from "./server-status";

const healthUrl = `${config.backendUrl}/health`;
const longAfterwards = 10 * config.serverRequestTimeoutMs;

describe("ServerStatus", () => {
  useFakeClock();

  it("leaves no retry waiting once the app is gone", async () => {
    await openApp("en-US");
    TestBed.inject(HttpTestingController).expectOne(healthUrl).error(new ProgressEvent("error"));

    TestBed.resetTestingModule();
    await vi.advanceTimersByTimeAsync(longAfterwards);

    expect(vi.getTimerCount()).toBe(0);
  });

  it("drops the request and the notice timer once the app is gone", async () => {
    await openApp("en-US");
    const status = TestBed.inject(ServerStatus);
    const request = TestBed.inject(HttpTestingController).expectOne(healthUrl);

    TestBed.resetTestingModule();
    await vi.advanceTimersByTimeAsync(longAfterwards);

    expect(request.cancelled).toBe(true);
    expect(status.isStarting()).toBe(false);
  });
});
