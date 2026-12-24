import { Component, computed, inject, input } from "@angular/core";
import { shortenAmount } from "../amount";
import { config } from "../config";
import type { SwapEvent } from "../swaps";
import type { Dictionary } from "../texts/en";
import { Texts } from "../texts/texts";
import { timeOfDay } from "../time-of-day";

function describeError({ of = "", reason = "", hours = "" }: SwapEvent["data"], log: Dictionary["eventLog"]): string | null {
  switch (reason) {
    case "below_fee":
      return log.belowFee;
    case "deposit_limit":
      return log.depositLimit;
    case "no_confirmations":
      return log.noConfirmations(hours);
    default:
      return log.paymentFailed[of as keyof typeof log.paymentFailed] ?? null;
  }
}

function describe(event: SwapEvent, log: Dictionary["eventLog"]): string | null {
  const { amount = "", asset = "", count = "", required = "", of = "", returned = "" } = event.data;
  const progress = `${count}/${required}`;

  switch (event.type) {
    case "swap_created":
      return log.swapCreated;
    case "waiting_for_deposit":
      return log.waitingForDeposit(asset);
    case "deposit_detected":
      return returned === "no" ? log.depositNotReturned(`${amount} ${asset}`) : log.depositDetected(`${amount} ${asset}`);
    case "confirmations":
      return log.confirmations[of as keyof typeof log.confirmations]?.(progress) ?? null;
    case "deposit_confirmed":
      return log.depositConfirmed(progress);
    case "rate_set":
      return log.rateSet(`${shortenAmount(amount, config.payoutShownDigits)} ${asset}`);
    case "payout_sent":
      return log.payoutSent;
    case "payout_retrying":
      return log.retrying[of as keyof typeof log.retrying]?.(progress) ?? null;
    case "payout_confirmed":
      return log.payoutConfirmed(progress);
    case "swap_completed":
      return log.swapCompleted;
    case "amount_outside_tolerance":
      return log.amountOutsideTolerance;
    case "late_deposit":
      return log.lateDeposit;
    case "swap_expired":
      return log.swapExpired;
    case "refund_sent":
      return log.refundSent;
    case "refund_confirmed":
      return log.refundConfirmed(progress);
    case "error":
      return describeError(event.data, log);
    default:
      return null;
  }
}

@Component({
  selector: "app-event-log",
  template: `
    @let log = texts.current().eventLog;
    <header>
      <h2>{{ log.title }}</h2>
      @if (isLive()) {
        <span class="live">{{ log.live }}</span>
      }
    </header>
    <ol>
      @for (line of lines(); track line.id) {
        <li>
          <time [attr.datetime]="line.at">{{ line.time }}</time>
          <span>{{ line.text }}</span>
        </li>
      }
    </ol>
  `,
  styleUrl: "./event-log.css",
})
export class EventLog {
  readonly events = input.required<SwapEvent[]>();
  readonly isLive = input.required<boolean>();

  protected readonly texts = inject(Texts);
  protected readonly lines = computed(() => {
    const log = this.texts.current().eventLog;

    return this.events().flatMap((event) => {
      const text = describe(event, log);

      return text === null ? [] : [{ id: event.id, at: event.created_at, time: timeOfDay(event.created_at), text }];
    });
  });
}
