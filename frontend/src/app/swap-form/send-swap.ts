import { HttpErrorResponse } from "@angular/common/http";
import { Component, computed, DestroyRef, inject, input, linkedSignal, output, signal, viewChild } from "@angular/core";
import { takeUntilDestroyed, toObservable } from "@angular/core/rxjs-interop";
import { Router } from "@angular/router";
import { defaultIfEmpty, filter, type Observable } from "rxjs";
import type { components } from "../api/schema";
import { RateLimit } from "../rate-limit";
import { ServerStatus } from "../server-status";
import type { Swap } from "../swaps";
import { Texts } from "../texts/texts";
import { afterBotCheck, type BotCheck } from "../turnstile/after-bot-check";
import { Turnstile } from "../turnstile/turnstile";
import type { AssetCode } from "./quotes";
import { type Refusal, refusalFrom, refusalText } from "./refusal";

type ErrorBody = components["schemas"]["ErrorBody"];
export type CreateSwap = (check: BotCheck) => Observable<Swap>;

@Component({
  selector: "app-send-swap",
  imports: [Turnstile],
  templateUrl: "./send-swap.html",
  styleUrls: ["../send-form.css", "./send-swap.css"],
})
export class SendSwap {
  private readonly router = inject(Router);
  private readonly server = inject(ServerStatus);
  private readonly rateLimit = inject(RateLimit);
  private readonly destroyed = inject(DestroyRef);
  private readonly turnstile = viewChild.required(Turnstile);
  private readonly sending = signal(false);

  readonly create = input.required<CreateSwap>();
  readonly question = input.required<string>();
  readonly known = input.required<Refusal | null>();
  readonly deposit = input.required<AssetCode>();
  readonly fieldsRefused = output<string[]>();
  readonly isSending = this.sending.asReadonly();

  private readonly creations = toObservable(this.create);
  private readonly refusal = linkedSignal<string, Refusal | null>({ source: this.question, computation: () => null });

  protected readonly texts = inject(Texts);
  protected readonly message = computed(() => {
    const refusal: Refusal | null = this.rateLimit.isReached() ? { code: "RATE_LIMITED" } : (this.refusal() ?? this.known());

    return refusalText(refusal, this.texts.current(), this.server.isStarting(), this.deposit());
  });

  forgetRefusal(): void {
    this.refusal.set(null);
  }

  send(): void {
    const create = this.create();

    this.sending.set(true);
    afterBotCheck(this.turnstile(), create, this.creations.pipe(filter((current) => current !== create)))
      .pipe(defaultIfEmpty(null), takeUntilDestroyed(this.destroyed))
      .subscribe({
        next: (swap) => (swap ? this.router.navigate(["/swap", swap.id]) : this.sending.set(false)),
        error: (error: unknown) => this.refused(error instanceof HttpErrorResponse ? error.error : error),
      });
  }

  private refused(answer: unknown): void {
    const body = answer as Partial<ErrorBody> | null;

    this.sending.set(false);
    this.turnstile().reset();

    if (body?.code === "VALIDATION") {
      this.fieldsRefused.emit(body.fields ?? []);

      return;
    }

    const refusal = refusalFrom(body);

    if (refusal.code === "NO_ANSWER") {
      this.server.check();
    }

    this.refusal.set(refusal);
  }
}
