import { HttpClient } from "@angular/common/http";
import { Injectable, inject, signal } from "@angular/core";
import { takeUntilDestroyed } from "@angular/core/rxjs-interop";
import { defer, exhaustMap, finalize, type Observable, retry, Subject, tap, timeout, timer } from "rxjs";
import { config } from "./config";

@Injectable({ providedIn: "root" })
export class ServerStatus {
  private readonly http = inject(HttpClient);
  private readonly waiting = signal(false);
  private readonly checks = new Subject<void>();

  readonly isStarting = this.waiting.asReadonly();

  constructor() {
    this.checks
      .pipe(
        exhaustMap(() => defer(() => this.untilItAnswers())),
        takeUntilDestroyed(),
      )
      .subscribe();
    this.check();
  }

  check(): void {
    this.checks.next();
  }

  private untilItAnswers(): Observable<string> {
    const slowAnswer = timer(config.serverStartingNoticeAfterMs).subscribe(() => this.waiting.set(true));

    return this.http.get(`${config.backendUrl}/health`, { responseType: "text" }).pipe(
      timeout(config.serverRequestTimeoutMs),
      tap({ error: () => this.waiting.set(true) }),
      retry({ delay: config.serverRetryDelayMs }),
      tap(() => this.waiting.set(false)),
      finalize(() => slowAnswer.unsubscribe()),
    );
  }
}
