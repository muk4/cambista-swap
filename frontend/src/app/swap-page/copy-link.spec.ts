import { TestBed } from "@angular/core/testing";
import { Router } from "@angular/router";
import { describe, expect, it } from "vitest";
import { fakeClipboard } from "../../testing/clipboard";
import { useFakeClock } from "../../testing/fake-clock";
import { ID, openSwap, type SwapPageUnderTest, swapBody } from "../../testing/swap-page";
import { config } from "../config";

const LINK = `${location.origin}/swap/${ID}`;

async function opened(language: string): Promise<SwapPageUnderTest> {
  const swap = await openSwap(language);

  await swap.answer();

  return swap;
}

function copyButton(swap: SwapPageUnderTest): HTMLButtonElement {
  return swap.page.querySelector("app-copy-link button") as HTMLButtonElement;
}

async function copy(swap: SwapPageUnderTest): Promise<void> {
  copyButton(swap).focus();
  copyButton(swap).click();
  await swap.wait(0);
}

async function copied(): Promise<SwapPageUnderTest> {
  fakeClipboard();
  const swap = await opened("en-US");

  await copy(swap);

  return swap;
}

function field(swap: SwapPageUnderTest): HTMLTextAreaElement | null {
  return swap.page.querySelector("app-copy-link textarea");
}

function fieldSelection(swap: SwapPageUnderTest): (number | null | undefined)[] {
  return [field(swap)?.selectionStart, field(swap)?.selectionEnd];
}

function refused(): Promise<void> {
  return Promise.reject(new DOMException("Write permission denied.", "NotAllowedError"));
}

describe("copying the link of a swap", () => {
  useFakeClock();

  it.each([
    ["en-US", "Save the link to come back to the swap", "Copy link", "Link copied"],
    ["pl-PL", "Zapisz link, by wrócić do swapu", "Kopiuj link", "Skopiowano link"],
  ])("copies the address of this swap page and says so to a screen reader (%s)", async (language, advice, button, done) => {
    const writeText = fakeClipboard();
    const swap = await opened(language);

    expect(swap.text("app-copy-link .save p")).toBe(advice);
    expect(swap.text("app-copy-link button")).toBe(button);
    expect(swap.page.querySelector("app-copy-link button svg")?.getAttribute("aria-hidden")).toBe("true");
    expect(swap.text("app-copy-link [role=status]")).toBe("");

    await copy(swap);

    expect(writeText.mock.calls).toEqual([[LINK]]);
    expect(swap.text("app-copy-link [role=status]")).toBe(done);
    expect(document.activeElement).toBe(copyButton(swap));
    expect(field(swap)).toBeNull();
  });

  it("takes the notice away after a while, so that the next copy is announced too", async () => {
    const swap = await copied();

    await swap.wait(config.copiedNoticeMs - 1);
    expect(swap.text("app-copy-link [role=status]")).toBe("Link copied");

    await swap.wait(1);
    expect(swap.text("app-copy-link [role=status]")).toBe("");

    await copy(swap);
    expect(swap.text("app-copy-link [role=status]")).toBe("Link copied");
  });

  it("counts that while from the last copy", async () => {
    const swap = await copied();

    await swap.wait(config.copiedNoticeMs - 1);
    await copy(swap);
    await swap.wait(config.copiedNoticeMs - 1);

    expect(swap.text("app-copy-link [role=status]")).toBe("Link copied");
  });
});

describe("copying the link of a swap without a clipboard", () => {
  useFakeClock();

  it.each([
    ["en-US", "Could not copy the link. Copy it yourself.", "Swap link", () => fakeClipboard(refused)],
    ["pl-PL", "Nie udało się skopiować linku. Skopiuj go ręcznie.", "Link do swapu", () => fakeClipboard(refused)],
    ["en-US", "Could not copy the link. Copy it yourself.", "Swap link", () => undefined],
  ])("shows the link, selected and ready to copy by hand (%s: %s)", async (language, message, label, arrange) => {
    arrange();
    const swap = await opened(language);

    await copy(swap);

    const shown = field(swap) as HTMLTextAreaElement;

    expect(swap.text("app-copy-link [role=status]")).toBe(message);
    expect([shown.value, shown.readOnly, shown.getAttribute("aria-label")]).toEqual([LINK, true, label]);
    expect(document.activeElement).toBe(shown);
    expect(fieldSelection(swap)).toEqual([0, LINK.length]);
  });

  it("keeps the link shown through the next refresh", async () => {
    fakeClipboard(refused);
    const swap = await opened("en-US");

    await copy(swap);
    await swap.wait(config.copiedNoticeMs);
    await swap.wait(config.swapRefreshMs);
    await swap.answer(swapBody(), [], 2);

    expect(field(swap)?.value).toBe(LINK);
  });

  it("selects the link again even when the field gets no new focus, as in a window that is not in front", async () => {
    fakeClipboard(refused);
    const swap = await opened("en-US");

    await copy(swap);
    field(swap)?.setSelectionRange(0, 0);
    copyButton(swap).click();
    await swap.wait(0);

    expect(fieldSelection(swap)).toEqual([0, LINK.length]);
  });

  it("goes back to the link on the next try and hides it once copying works", async () => {
    fakeClipboard(refused);
    const swap = await opened("en-US");

    await copy(swap);
    await copy(swap);
    expect(document.activeElement).toBe(field(swap));

    fakeClipboard();
    await copy(swap);

    expect(field(swap)).toBeNull();
    expect(swap.text("app-copy-link [role=status]")).toBe("Link copied");
  });
});

describe("leaving a swap while its link is being copied", () => {
  useFakeClock();

  it("says nothing when the page is left before the clipboard refuses", async () => {
    let refuse: () => void = () => undefined;

    fakeClipboard(
      () =>
        new Promise((_resolve, reject) => {
          refuse = () => reject(new DOMException("Write permission denied.", "NotAllowedError"));
        }),
    );
    const swap = await opened("en-US");

    await copy(swap);
    await TestBed.inject(Router).navigateByUrl("/");
    await swap.wait(0);
    refuse();
    await swap.wait(0);

    expect(swap.page.querySelector("app-copy-link")).toBeNull();
  });
});
