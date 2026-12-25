import { concatMap, NEVER, type Observable, of, takeUntil, throwError, timeout } from "rxjs";
import type { components } from "../api/schema";
import { config } from "../config";
import type { Turnstile } from "./turnstile";

export type BotCheck = Pick<components["schemas"]["NewSwapBody"], "turnstile_token">;

const noToken: Partial<components["schemas"]["ErrorBody"]> = { code: "BOT_CHECK" };

export function afterBotCheck<Answer>(
  turnstile: Turnstile,
  send: (check: BotCheck) => Observable<Answer>,
  abandoned: Observable<unknown> = NEVER,
): Observable<Answer> {
  return turnstile.nextToken().pipe(
    timeout({ first: config.turnstileTimeoutMs, with: () => of(null) }),
    takeUntil(abandoned),
    concatMap((token) => (token === null ? throwError(() => noToken) : send(Object.fromEntries([["turnstile_token", token]]) as BotCheck))),
  );
}
