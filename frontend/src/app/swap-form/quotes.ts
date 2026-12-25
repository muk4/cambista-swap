import { HttpClient, HttpErrorResponse, HttpParams } from "@angular/common/http";
import { Injectable, inject } from "@angular/core";
import { catchError, type MonoTypeOperatorFunction, map, type Observable, of, pipe, repeat, retry, throwError, timeout, timer } from "rxjs";
import { shortenAmount } from "../amount";
import type { components, paths } from "../api/schema";
import { config } from "../config";
import { RateLimit } from "../rate-limit";
import { retryDelayAfter } from "../too-many-requests";
import type { Limits } from "./limits";

type Query = paths["/quote"]["get"]["parameters"]["query"];
type QuoteBody = components["schemas"]["QuoteBody"];
type ErrorBody = components["schemas"]["ErrorBody"];
type LimitFields = Pick<QuoteBody, "minimum" | "maximum" | "minimum_usd" | "maximum_usd">;

export type AssetCode = Query["deposit_asset"];
export type RateType = Query["rate_type"];
export type Shortage = components["schemas"]["ShortageBody"];
export type ExampleOffer = components["schemas"]["ExampleBody"];

export interface Question {
  deposit: AssetCode;
  payout: AssetCode;
  rateType: RateType;
  amount: string | undefined;
}

export interface Quote {
  depositAmount: string;
  payoutAmount: string;
}

export interface Answer {
  question: Question;
  limits: Limits | null;
  quote: Quote | null;
  shortage: Shortage | null;
  downNetwork: AssetCode | null;
}

export function quotedPayout(amount: string, rateType: RateType): string {
  const shown = shortenAmount(amount, config.payoutShownDigits);

  return rateType === "floating" ? `≈ ${shown}` : shown;
}

function paramsFor({ deposit, payout, rateType, amount }: Question): HttpParams {
  const params = new HttpParams().set("deposit_asset", deposit).set("payout_asset", payout).set("rate_type", rateType);

  return amount === undefined ? params : params.set("amount", amount);
}

function limitsFrom(fields: Partial<LimitFields>): Limits | null {
  if (!(fields.minimum && fields.maximum && fields.minimum_usd && fields.maximum_usd)) {
    return null;
  }

  return { minimum: fields.minimum, maximum: fields.maximum, minimumUsd: fields.minimum_usd, maximumUsd: fields.maximum_usd };
}

function quoted(question: Question, body: QuoteBody): Answer {
  const quote = { depositAmount: body.deposit_amount, payoutAmount: body.payout_amount };

  return { question, limits: limitsFrom(body), quote, shortage: body.shortage ?? null, downNetwork: (body.down_network ?? null) as AssetCode | null };
}

function refused(question: Question, error: unknown): Observable<Answer> {
  const body = error instanceof HttpErrorResponse && error.status === 422 ? (error.error as ErrorBody) : null;

  if (!body?.fields.includes("amount")) {
    return throwError(() => error);
  }

  return of({ question, limits: limitsFrom(body.params), quote: null, shortage: null, downNetwork: null });
}

@Injectable({ providedIn: "root" })
export class Quotes {
  private readonly http = inject(HttpClient);
  private readonly rateLimit = inject(RateLimit);

  watch(question: Question): Observable<Answer> {
    return this.http.get<QuoteBody>(`${config.backendUrl}/quote`, { params: paramsFor(question) }).pipe(
      timeout(config.serverRequestTimeoutMs),
      map((body) => quoted(question, body)),
      catchError((error: unknown) => refused(question, error)),
      this.refreshed(),
    );
  }

  watchExample(rateType: RateType): Observable<ExampleOffer> {
    const params = new HttpParams().set("rate_type", rateType);

    return this.http
      .get<ExampleOffer>(`${config.backendUrl}/swaps/example`, { params })
      .pipe(timeout(config.serverRequestTimeoutMs), this.refreshed());
  }

  private refreshed<Value>(): MonoTypeOperatorFunction<Value> {
    return pipe(
      this.rateLimit.noteAnswers<Value>(),
      retry({ delay: (error: unknown) => timer(retryDelayAfter(error)) }),
      repeat({ delay: config.quoteRefreshMs }),
    );
  }
}
