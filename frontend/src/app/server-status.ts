import { HttpClient } from "@angular/common/http";
import { Injectable, inject, signal } from "@angular/core";
import { takeUntilDestroyed } from "@angular/core/rxjs-interop";
import { retry, tap, timeout, timer } from "rxjs";
import { config } from "./config";

@Injectable({ providedIn: "root" })
export class ServerStatus {
  private readonly waiting = signal(false);

  readonly isStarting = this.waiting.asReadonly();

  constructor() {
    const slowAnswer = timer(config.serverStartingNoticeAfterMs)
      .pipe(takeUntilDestroyed())
      .subscribe(() => this.waiting.set(true));

    inject(HttpClient)
      .get(`${config.backendUrl}/health`, { responseType: "text" })
      .pipe(
        timeout(config.serverRequestTimeoutMs),
        tap({ error: () => this.waiting.set(true) }),
        retry({ delay: config.serverRetryDelayMs }),
        takeUntilDestroyed(),
      )
      .subscribe(() => {
        slowAnswer.unsubscribe();
        this.waiting.set(false);
      });
  }
}
