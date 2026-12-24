import { HttpClient, HttpErrorResponse } from "@angular/common/http";
import { Injectable, inject } from "@angular/core";
import { catchError, concatMap, map, type Observable, of, repeat, retry, takeWhile, tap, throwError, timeout, timer } from "rxjs";
import type { components } from "./api/schema";
import { config } from "./config";
import { LastSwap } from "./last-swap";
import { RateLimit } from "./rate-limit";
import { retryDelayAfter } from "./too-many-requests";

export type Swap = components["schemas"]["SwapBody"];
export type SwapEvent = components["schemas"]["EventBody"];
export type NewSwap = components["schemas"]["NewSwapBody"];
export type NewExample = components["schemas"]["NewExampleBody"];

export type Watched = { kind: "found"; swap: Swap; events: SwapEvent[]; isLive: boolean } | { kind: "missing" };

const finalStatuses: Swap["status"][] = ["completed", "refunded", "failed"];

function isUnknown(error: unknown): boolean {
  return error instanceof HttpErrorResponse && error.status === 404;
}

function saysNoSuchSwap(error: unknown): boolean {
  return error instanceof HttpErrorResponse && error.error?.code === "NOT_FOUND";
}

function retried(error: unknown): Observable<unknown> {
  return isUnknown(error) ? throwError(() => error) : timer(retryDelayAfter(error));
}

@Injectable({ providedIn: "root" })
export class Swaps {
  private readonly http = inject(HttpClient);
  private readonly rateLimit = inject(RateLimit);
  private readonly lastSwap = inject(LastSwap);

  create(swap: NewSwap): Observable<Swap> {
    return this.post("/swaps", swap);
  }

  createExample(example: NewExample): Observable<Swap> {
    return this.post("/swaps/example", example);
  }

  private post(path: string, body: NewSwap | NewExample): Observable<Swap> {
    return this.http.post<Swap>(`${config.backendUrl}${path}`, body).pipe(
      timeout(config.serverRequestTimeoutMs),
      tap((created) => this.lastSwap.remember(created.id)),
    );
  }

  watch(id: string): Observable<Watched> {
    const url = `${config.backendUrl}/swaps/${encodeURIComponent(id)}`;
    const events: SwapEvent[] = [];
    const readNewEvents = (swap: Swap): Observable<Watched> =>
      this.http.get<SwapEvent[]>(`${url}/events`, { params: { after: events.at(-1)?.id ?? 0 } }).pipe(
        map((fresh) => {
          events.push(...fresh);

          return { kind: "found", swap, events: [...events], isLive: !finalStatuses.includes(swap.status) };
        }),
      );

    return this.http.get<Swap>(url).pipe(
      concatMap(readNewEvents),
      timeout(config.serverRequestTimeoutMs),
      this.rateLimit.noteAnswers(),
      retry({ delay: retried }),
      repeat({ delay: config.swapRefreshMs }),
      takeWhile((watched) => watched.kind === "found" && watched.isLive, true),
      catchError((error: unknown) => {
        if (saysNoSuchSwap(error)) {
          this.lastSwap.forget(id);
        }

        return isUnknown(error) ? of<Watched>({ kind: "missing" }) : throwError(() => error);
      }),
    );
  }
}
