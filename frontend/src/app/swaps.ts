import { HttpClient, HttpErrorResponse } from "@angular/common/http";
import { Injectable, inject } from "@angular/core";
import { catchError, concatMap, map, type Observable, of, repeat, retry, takeWhile, tap, throwError, timeout, timer } from "rxjs";
import type { components } from "./api/schema";
import { config } from "./config";
import { ServerStatus } from "./server-status";

export type Swap = components["schemas"]["SwapBody"];
export type SwapEvent = components["schemas"]["EventBody"];
export type NewSwap = components["schemas"]["NewSwapBody"];

export type Watched = { kind: "found"; swap: Swap; events: SwapEvent[]; isLive: boolean } | { kind: "missing" };

const finalStatuses: Swap["status"][] = ["completed", "refunded", "failed"];

function isUnknown(error: unknown): boolean {
  return error instanceof HttpErrorResponse && error.status === 404;
}

function retried(error: unknown): Observable<unknown> {
  return isUnknown(error) ? throwError(() => error) : timer(config.serverRetryDelayMs);
}

@Injectable({ providedIn: "root" })
export class Swaps {
  private readonly http = inject(HttpClient);
  private readonly server = inject(ServerStatus);

  create(swap: NewSwap): Observable<Swap> {
    return this.http.post<Swap>(`${config.backendUrl}/swaps`, swap).pipe(timeout(config.serverRequestTimeoutMs));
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
      tap({ error: () => this.server.check() }),
      retry({ delay: retried }),
      repeat({ delay: config.swapRefreshMs }),
      takeWhile((watched) => watched.kind === "found" && watched.isLive, true),
      catchError((error: unknown) => (isUnknown(error) ? of<Watched>({ kind: "missing" }) : throwError(() => error))),
    );
  }
}
