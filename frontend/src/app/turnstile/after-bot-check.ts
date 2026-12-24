import { concatMap, defaultIfEmpty, type Observable, of, takeUntil, throwError, timeout } from "rxjs";
import type { components } from "../api/schema";
import { config } from "../config";
import type { Turnstile } from "./turnstile";

const noToken: Partial<components["schemas"]["ErrorBody"]> = { code: "BOT_CHECK" };

export function afterBotCheck<Answer>(
  turnstile: Turnstile,
  changes: Observable<unknown>,
  send: (token: string) => Observable<Answer>,
): Observable<Answer | null> {
  return turnstile.nextToken().pipe(
    timeout({ first: config.turnstileTimeoutMs, with: () => of(null) }),
    takeUntil(changes),
    defaultIfEmpty(undefined),
    concatMap((token) => {
      if (token === undefined) {
        return of(null);
      }

      return token === null ? throwError(() => noToken) : send(token);
    }),
  );
}
