import { provideHttpClientTesting } from "@angular/common/http/testing";
import { type ComponentFixture, TestBed } from "@angular/core/testing";
import { vi } from "vitest";
import { App } from "../app/app";
import { appConfig } from "../app/app.config";

export interface OpenApp {
  fixture: ComponentFixture<App>;
  page: HTMLElement;
  wait(milliseconds: number): Promise<void>;
}

export function openApp(browserLanguage: string): OpenApp {
  vi.spyOn(navigator, "language", "get").mockReturnValue(browserLanguage);
  TestBed.configureTestingModule({ providers: [...appConfig.providers, provideHttpClientTesting()] });

  const fixture = TestBed.createComponent(App);

  async function wait(milliseconds: number): Promise<void> {
    await vi.advanceTimersByTimeAsync(milliseconds);
    fixture.detectChanges();
  }

  fixture.detectChanges();

  return { fixture, page: fixture.nativeElement as HTMLElement, wait };
}
