import { Component, computed, inject, input } from "@angular/core";
import { toObservable, toSignal } from "@angular/core/rxjs-interop";
import { RouterLink } from "@angular/router";
import { EMPTY, map, type Observable, startWith, switchMap, timer } from "rxjs";
import { shortenAmount } from "../amount";
import { offer } from "../api/schema";
import { config } from "../config";
import { PageLink } from "../page-link";
import { RateLimit } from "../rate-limit";
import { ServerNotice } from "../server-notice/server-notice";
import { type Swap, Swaps } from "../swaps";
import { Texts } from "../texts/texts";
import { Deposit } from "./deposit";
import { EventLog } from "./event-log";
import { Instruction } from "./instruction";
import { Steps } from "./steps";
import { SwapActions } from "./swap-actions";

function countdown(swap: Swap | undefined): Observable<number> {
  if (!swap) {
    return EMPTY;
  }

  const deadline = Date.now() + swap.seconds_left * 1000;

  return timer(1000, 1000).pipe(
    map(() => Math.max(0, Math.round((deadline - Date.now()) / 1000))),
    startWith(swap.seconds_left),
  );
}

function clockTime(seconds: number): string {
  const parts = [Math.floor(seconds / 60) % 60, seconds % 60].map((part) => String(part).padStart(2, "0"));

  return [Math.floor(seconds / 3600), ...parts].join(":");
}

@Component({
  selector: "app-swap-page",
  imports: [Deposit, EventLog, Instruction, PageLink, RouterLink, ServerNotice, Steps, SwapActions],
  templateUrl: "./swap-page.html",
  styleUrls: ["./swap-page.css", "../example-note.css"],
})
export class SwapPage {
  private readonly swaps = inject(Swaps);

  readonly id = input.required<string>();

  private readonly watched = toSignal(toObservable(this.id).pipe(switchMap((id) => this.swaps.watch(id))));

  protected readonly texts = inject(Texts);
  protected readonly networks = offer.networks;
  protected readonly tolerance = offer.tolerancePercent;
  protected readonly isRateLimited = inject(RateLimit).isReached;
  protected readonly isMissing = computed(() => this.watched()?.kind === "missing");
  protected readonly found = computed(() => {
    const watched = this.watched();

    return watched?.kind === "found" ? watched : null;
  });
  protected readonly isPayoutSet = computed(() => {
    const swap = this.found()?.swap;

    return swap?.rate_type === "fixed" || (swap?.received_amount ?? null) !== null;
  });
  protected readonly payout = computed(() => {
    const swap = this.found()?.swap;

    return swap ? `${shortenAmount(swap.payout_amount, config.payoutShownDigits)} ${swap.payout_asset}` : "";
  });

  private readonly seconds = toSignal(toObservable(computed(() => this.found()?.swap)).pipe(switchMap(countdown)));

  private readonly secondsLeft = computed(() => this.seconds() ?? this.found()?.swap.seconds_left ?? 0);

  protected readonly timeLeft = computed(() => clockTime(this.secondsLeft()));
  protected readonly isEnding = computed(() => this.secondsLeft() <= config.expiryWarningSeconds);
}
