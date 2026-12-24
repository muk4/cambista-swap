import { Location } from "@angular/common";
import { HttpTestingController, type TestRequest } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { Router } from "@angular/router";
import { type OpenApp, openApp } from "./open-app";
import { reading } from "./reading";

export interface ExplanationPage extends OpenApp {
  text(selector: string): string;
  texts(selector: string): string[];
  links(selector: string): (string | null)[];
  requests(): TestRequest[];
  go(path: string): Promise<void>;
  back(): Promise<void>;
}

export function chooseLanguage(page: HTMLElement, label: string): void {
  [...page.querySelectorAll<HTMLButtonElement>("app-header .languages button")].find((button) => button.textContent?.trim() === label)?.click();
}

export async function openExplanation(browserLanguage: string, path: string): Promise<ExplanationPage> {
  const app = await openApp(browserLanguage, path);
  const { text, texts } = reading(app.page);

  await app.wait(0);

  function links(selector: string): (string | null)[] {
    return [...app.page.querySelectorAll(selector)].map((link) => link.getAttribute("href"));
  }

  function requests(): TestRequest[] {
    return TestBed.inject(HttpTestingController).match(() => true);
  }

  async function go(next: string): Promise<void> {
    const router = TestBed.inject(Router);

    router.setUpLocationChangeListener();
    await router.navigateByUrl(next);
    await app.wait(0);
  }

  async function back(): Promise<void> {
    TestBed.inject(Location).back();
    await app.wait(10);
  }

  return { ...app, text, texts, links, requests, go, back };
}
