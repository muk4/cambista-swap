import { HttpTestingController } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { describe, expect, it } from "vitest";
import { openExplanation } from "../../testing/explanation-page";
import { useFakeClock } from "../../testing/fake-clock";
import { ID } from "../../testing/swap-page";
import { config } from "../config";

function menuButton(page: HTMLElement): HTMLButtonElement {
  return page.querySelector("app-header button.menu") as HTMLButtonElement;
}

function link(page: HTMLElement, label: string): HTMLAnchorElement {
  return [...page.querySelectorAll<HTMLAnchorElement>("app-header nav a")].find(
    (anchor) => anchor.textContent?.trim() === label,
  ) as HTMLAnchorElement;
}

describe("Header navigation", () => {
  useFakeClock();

  it.each([
    ["en-US", ["Swap", "How it works", "About"], "Menu"],
    ["pl-PL", ["Swap", "Jak to działa", "O projekcie"], "Menu"],
  ])("leads to every page in a %s browser", async (language, labels, menu) => {
    const page = await openExplanation(language, "/about");

    expect(page.texts("app-header nav a")).toEqual(labels);
    expect(page.links("app-header nav a")).toEqual(["/", "/how-it-works", "/about"]);
    expect(menuButton(page.page).getAttribute("aria-label")).toBe(menu);
  });

  it.each([
    ["/", "Swap"],
    [`/swap/${ID}`, "Swap"],
    ["/how-it-works", "How it works"],
    ["/about", "About"],
  ])("marks where the visitor is on %s", async (path, current) => {
    const page = await openExplanation("en-US", path);

    expect(page.texts("app-header nav a[aria-current=page]")).toEqual([current]);
  });

  it("opens both pages from the form while the server is unreachable", async () => {
    const page = await openExplanation("en-US", "/");

    TestBed.inject(HttpTestingController).expectOne(`${config.backendUrl}/health`).error(new ProgressEvent("error"));
    await page.wait(0);

    link(page.page, "How it works").click();
    await page.wait(0);

    expect(page.text("main h1")).toBe("How it works");

    link(page.page, "About").click();
    await page.wait(0);

    expect(page.text("main h1")).toBe("About");
  });
});

describe("Header menu on a phone", () => {
  useFakeClock();

  it("folds the links into a menu that closes after a choice", async () => {
    const page = await openExplanation("en-US", "/");
    const button = menuButton(page.page);

    function state(): unknown[] {
      return [button.getAttribute("aria-expanded"), page.page.querySelector("app-header nav")?.classList.contains("open")];
    }

    expect(state()).toEqual(["false", false]);

    button.click();
    await page.wait(0);

    expect(state()).toEqual(["true", true]);

    link(page.page, "About").click();
    await page.wait(0);

    expect(state()).toEqual(["false", false]);
  });

  it("closes the menu when the visitor goes to the start page by the name of the service", async () => {
    const page = await openExplanation("en-US", "/about");
    const button = menuButton(page.page);

    button.click();
    (page.page.querySelector("app-header .brand") as HTMLAnchorElement).click();
    await page.wait(0);

    expect(button.getAttribute("aria-expanded")).toBe("false");
  });

  it("closes the menu on a second click, on Escape and on the page it already shows", async () => {
    const page = await openExplanation("en-US", "/about");
    const button = menuButton(page.page);

    button.click();
    button.click();
    await page.wait(0);

    expect(button.getAttribute("aria-expanded")).toBe("false");

    button.click();
    await page.wait(0);
    link(page.page, "About").dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await page.wait(0);

    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(button);

    button.click();
    await page.wait(0);
    link(page.page, "About").click();
    await page.wait(0);

    expect(button.getAttribute("aria-expanded")).toBe("false");
  });
});
