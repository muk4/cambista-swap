import { describe, expect, it } from "vitest";
import { openExplanation } from "../../testing/explanation-page";
import { useFakeClock } from "../../testing/fake-clock";

describe("About", () => {
  useFakeClock();

  it.each([
    [
      "en-US",
      "About",
      "Cambista Swap is a demo of crypto swaps. The transactions are real and you can see them in explorers, but the networks are test networks and the coins are worth nothing.",
      "Code on GitHub",
    ],
    [
      "pl-PL",
      "O projekcie",
      "Cambista Swap to demo wymiany krypto. Transakcje są prawdziwe i widać je w eksploratorach, ale sieci są testowe, a monety nie są nic warte.",
      "Kod na GitHubie",
    ],
  ])("describes the demo and links to the code in a %s browser", async (language, title, description, code) => {
    const page = await openExplanation(language, "/about");

    expect(page.text("main h1")).toBe(title);
    expect(page.texts("main > app-about > p")).toEqual([description]);
    expect(page.texts("main > app-about > a")).toEqual([code]);
    expect(page.links("main > app-about > a")).toEqual(["https://github.com/muk4/cambista-swap"]);
  });

  it("opens before the server answers, so also while it is asleep or unreachable", async () => {
    const page = await openExplanation("en-US", "/about");

    expect(page.text("main h1")).toBe("About");
    expect(page.requests().map((request) => request.request.method)).toEqual(["GET"]);
  });
});
