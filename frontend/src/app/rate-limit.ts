import { HttpErrorResponse } from "@angular/common/http";
import { Injectable, inject, signal } from "@angular/core";
import { type MonoTypeOperatorFunction, tap } from "rxjs";
import { config } from "./config";
import { ServerStatus } from "./server-status";

export function isRateLimited(error: unknown): boolean {
  return error instanceof HttpErrorResponse && error.status === 429;
}

export function retryDelayAfter(error: unknown): number {
  return isRateLimited(error) ? config.rateLimitedRetryDelayMs : config.serverRetryDelayMs;
}

@Injectable({ providedIn: "root" })
export class RateLimit {
  private readonly server = inject(ServerStatus);
  private readonly refused = signal(false);

  readonly isReached = this.refused.asReadonly();

  noteAnswers<T>(): MonoTypeOperatorFunction<T> {
    return tap({ next: () => this.refused.set(false), error: (error: unknown) => this.failed(error) });
  }

  private failed(error: unknown): void {
    this.refused.set(isRateLimited(error));

    if (!this.refused()) {
      this.server.check();
    }
  }
}
