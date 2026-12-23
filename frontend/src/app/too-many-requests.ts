import { HttpErrorResponse } from "@angular/common/http";
import { config } from "./config";

export function isRateLimited(error: unknown): boolean {
  return error instanceof HttpErrorResponse && error.status === 429;
}

export function retryDelayAfter(error: unknown): number {
  return isRateLimited(error) ? config.rateLimitedRetryDelayMs : config.serverRetryDelayMs;
}
