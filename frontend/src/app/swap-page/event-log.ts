import { Component, computed, inject, input } from "@angular/core";
import { shortenAmount } from "../amount";
import { config } from "../config";
import type { SwapEvent } from "../swaps";
import type { Dictionary } from "../texts/en";
import { Texts } from "../texts/texts";

const timeOfDay = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });

function describe(event: SwapEvent, log: Dictionary["eventLog"]): string | null {
  const { amount = "", asset = "", count = "", required = "", of = "" } = event.data;
  const progress = `${count}/${required}`;

  switch (event.type) {
    case "swap_created":
      return log.swapCreated;
    case "waiting_for_deposit":
      return log.waitingForDeposit(asset);
    case "deposit_detected":
      return log.depositDetected(`${amount} ${asset}`);
    case "confirmations":
      return of === "payout" ? log.confirmations.payout(progress) : log.confirmations.deposit(progress);
    case "deposit_confirmed":
      return log.depositConfirmed(progress);
    case "rate_set":
      return log.rateSet(`${shortenAmount(amount, config.payoutShownDigits)} ${asset}`);
    case "payout_sent":
      return log.payoutSent;
    case "payout_confirmed":
      return log.payoutConfirmed(progress);
    case "swap_completed":
      return log.swapCompleted;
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

      return text === null ? [] : [{ id: event.id, at: event.created_at, time: timeOfDay.format(new Date(event.created_at)), text }];
    });
  });
}
