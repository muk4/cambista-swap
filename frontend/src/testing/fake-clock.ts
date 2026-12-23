import { afterEach, beforeEach, vi } from "vitest";

export function useFakeClock(): void {
  beforeEach(() => vi.useFakeTimers());

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });
}
