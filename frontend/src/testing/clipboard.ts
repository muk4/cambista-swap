import { afterEach, type Mock, vi } from "vitest";

afterEach(() => {
  Reflect.deleteProperty(navigator, "clipboard");
});

export function fakeClipboard(answer: () => Promise<void> = () => Promise.resolve()): Mock<(text: string) => Promise<void>> {
  const writeText = vi.fn<(text: string) => Promise<void>>(answer);

  Object.defineProperty(navigator, "clipboard", { configurable: true, value: Object.fromEntries([["writeText", writeText]]) });

  return writeText;
}
