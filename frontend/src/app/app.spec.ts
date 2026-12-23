import { TestBed } from "@angular/core/testing";
import { describe, expect, it } from "vitest";
import { App } from "./app";
import { appConfig } from "./app.config";

describe("App", () => {
  it("renders the service name", async () => {
    TestBed.configureTestingModule({ providers: appConfig.providers });
    const fixture = TestBed.createComponent(App);

    await fixture.whenStable();

    expect(fixture.nativeElement.textContent).toContain("cambista-swap");
  });
});
