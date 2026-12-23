import { HttpTestingController, type TestRequest } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { type OpenApp, openApp } from "./open-app";
import { reading } from "./reading";

export interface ExplanationPage extends OpenApp {
  text(selector: string): string;
  texts(selector: string): string[];
  links(selector: string): (string | null)[];
  requests(): TestRequest[];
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

  return { ...app, text, texts, links, requests };
}
