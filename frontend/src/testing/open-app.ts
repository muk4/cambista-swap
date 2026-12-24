import { provideHttpClientTesting } from "@angular/common/http/testing";
import { type ComponentFixture, TestBed } from "@angular/core/testing";
import { Router } from "@angular/router";
import { vi } from "vitest";
import { App } from "../app/app";
import { appConfig } from "../app/app.config";
import { IS_BOT_CHECK_ON, TURNSTILE } from "../app/turnstile/turnstile-api";
import { type FakeTurnstile, fakeTurnstile } from "./fake-turnstile";

export interface OpenApp {
  fixture: ComponentFixture<App>;
  page: HTMLElement;
  turnstile: FakeTurnstile;
  wait(milliseconds: number): Promise<void>;
}

export async function openApp(browserLanguage: string, path = "/"): Promise<OpenApp> {
  vi.spyOn(navigator, "language", "get").mockReturnValue(browserLanguage);
  const turnstile = fakeTurnstile();

  TestBed.configureTestingModule({
    providers: [
      ...appConfig.providers,
      provideHttpClientTesting(),
      { provide: TURNSTILE, useValue: () => turnstile.load() },
      { provide: IS_BOT_CHECK_ON, useValue: true },
    ],
  });

  const fixture = TestBed.createComponent(App);

  async function wait(milliseconds: number): Promise<void> {
    await vi.advanceTimersByTimeAsync(milliseconds);
    fixture.detectChanges();
  }

  await TestBed.inject(Router).navigateByUrl(path);
  fixture.detectChanges();

  return { fixture, page: fixture.nativeElement as HTMLElement, turnstile, wait };
}
