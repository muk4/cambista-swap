import { describe, expect, it } from "vitest";
import { chooseLanguage, openExplanation } from "../testing/explanation-page";
import { useFakeClock } from "../testing/fake-clock";
import { ID } from "../testing/swap-page";

describe("Tab title", () => {
  useFakeClock();

  it.each([
    ["/", "New swap - Cambista Swap", "Nowy swap - Cambista Swap"],
    [`/swap/${ID}`, "Swap - Cambista Swap", "Swap - Cambista Swap"],
    ["/how-it-works", "How it works - Cambista Swap", "Jak to działa - Cambista Swap"],
    ["/about", "About - Cambista Swap", "O projekcie - Cambista Swap"],
    ["/nowhere", "New swap - Cambista Swap", "Nowy swap - Cambista Swap"],
  ])("names the page on %s and follows the language switch", async (path, english, polish) => {
    const page = await openExplanation("en-US", path);

    expect(document.title).toBe(english);

    chooseLanguage(page.page, "PL");
    await page.wait(0);

    expect(document.title).toBe(polish);
  });

  it("follows the visitor to another page and back in the browser", async () => {
    const page = await openExplanation("en-US", "/about");

    await page.go("/how-it-works");

    expect(document.title).toBe("How it works - Cambista Swap");

    await page.back();

    expect(document.title).toBe("About - Cambista Swap");
  });
});
