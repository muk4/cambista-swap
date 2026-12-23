import { HttpTestingController } from "@angular/common/http/testing";
import { TestBed } from "@angular/core/testing";
import { describe, expect, it } from "vitest";
import { cascaded } from "../../testing/cascade";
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

function tabOrder(page: HTMLElement, hidden: string): string[] {
  return [...page.querySelectorAll("app-header a, app-header button")]
    .filter((element) => !element.closest(hidden))
    .map((element) => element.getAttribute("aria-label") ?? element.textContent?.trim() ?? "");
}

async function openMenu(path: string) {
  const page = await openExplanation("en-US", path);
  const button = menuButton(page.page);

  button.click();
  await page.wait(0);

  return { page, button };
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
    expect(page.page.querySelector(`#${menuButton(page.page).getAttribute("aria-controls")}`)).toBe(page.page.querySelector("app-header nav"));
  });

  it.each([
    ["on a phone", ".languages.wide", ["Cambista Swap", "PL", "EN", "Menu", "Swap", "How it works", "About"]],
    ["on a wider screen", ".languages.narrow, .menu", ["Cambista Swap", "Swap", "How it works", "About", "PL", "EN"]],
  ])("is walked with Tab in the order it is seen %s", async (_screen, hidden, order) => {
    const page = await openExplanation("en-US", "/about");

    expect(tabOrder(page.page, hidden)).toEqual(order);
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
    const { page, button } = await openMenu("/about");

    (page.page.querySelector("app-header .brand") as HTMLAnchorElement).click();
    await page.wait(0);

    expect(button.getAttribute("aria-expanded")).toBe("false");
  });

  it("closes the menu on a second click and on the page it already shows", async () => {
    const page = await openExplanation("en-US", "/about");
    const button = menuButton(page.page);

    button.click();
    button.click();
    await page.wait(0);

    expect(button.getAttribute("aria-expanded")).toBe("false");

    button.click();
    await page.wait(0);
    link(page.page, "About").click();
    await page.wait(0);

    expect(button.getAttribute("aria-expanded")).toBe("false");
  });
});

describe("Closing the header menu without a choice", () => {
  useFakeClock();

  it.each(["app-header nav a", "app-header .brand", "body"])("closes the menu on Escape when the focus is on %s", async (focused) => {
    const { page, button } = await openMenu("/about");

    (document.querySelector(focused) as HTMLElement).dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await page.wait(0);

    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(button);
  });

  it("leaves the focus where it is on Escape when the menu is closed", async () => {
    const page = await openExplanation("en-US", "/about");
    const about = link(page.page, "About");

    document.body.append(page.page);
    about.focus();
    about.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await page.wait(0);

    expect(document.activeElement).toBe(about);
    page.page.remove();
  });

  it("closes the menu when the visitor goes back in the browser", async () => {
    const page = await openExplanation("en-US", "/about");
    const button = menuButton(page.page);

    await page.go("/how-it-works");
    button.click();
    await page.wait(0);

    expect(button.getAttribute("aria-expanded")).toBe("true");

    await page.back();

    expect(page.text("main h1")).toBe("About");
    expect(button.getAttribute("aria-expanded")).toBe("false");
  });
});

describe("Focus after a choice in the header", () => {
  useFakeClock();

  function main(page: HTMLElement): HTMLElement {
    return page.querySelector("main") as HTMLElement;
  }

  it.each(["How it works", "About", "Swap"])("moves to the main content after choosing %s from the menu", async (label) => {
    const { page } = await openMenu("/about");
    const chosen = link(page.page, label);

    chosen.focus();
    chosen.click();
    await page.wait(0);

    expect(document.activeElement).toBe(main(page.page));
  });

  it("moves to the main content after choosing the name of the service", async () => {
    const page = await openExplanation("en-US", "/about");

    (page.page.querySelector("app-header .brand") as HTMLAnchorElement).click();
    await page.wait(0);

    expect(document.activeElement).toBe(main(page.page));
    expect(cascaded(main(page.page), "outline")).toBe("none");
  });

  it.each(["ctrlKey", "metaKey", "shiftKey"])("stays on the link when %s opens it elsewhere", async (key) => {
    const page = await openExplanation("en-US", "/about");
    const chosen = link(page.page, "How it works");

    chosen.addEventListener("click", (click) => click.preventDefault());
    chosen.focus();
    chosen.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, [key]: true }));
    await page.wait(0);

    expect(document.activeElement).toBe(chosen);
  });

  it("is not taken when the visitor goes back in the browser", async () => {
    const page = await openExplanation("en-US", "/about");

    await page.go("/how-it-works");
    await page.back();

    expect(page.text("main h1")).toBe("About");
    expect(document.activeElement).toBe(document.body);
  });
});
