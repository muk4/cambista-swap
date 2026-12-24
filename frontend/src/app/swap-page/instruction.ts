import { Component, computed, inject, input } from "@angular/core";
import { shortenAddress } from "../address";
import type { Swap } from "../swaps";
import { Texts } from "../texts/texts";
import { timeOfDay } from "../time-of-day";

@Component({
  selector: "app-instruction",
  template: `
    @let page = texts.current().swapPage;
    @switch (swap().status) {
      @case ("confirming") {
        <h1>{{ page.confirming(progress()) }}</h1>
        <p>{{ page.usualTime(swap().deposit_asset) }}</p>
      }
      @case ("paying_out") {
        <h1>{{ page.payingOut(progress()) }}</h1>
        <p>{{ page.payingTo(address()) }} {{ page.usualTime(swap().payout_asset) }}</p>
      }
      @case ("completed") {
        <div class="completed">
          <h1>{{ page.completed }}</h1>
          <p>{{ page.paidOut(payout(), address()) }}</p>
        </div>
      }
      @case ("expired") {
        <div class="expired">
          <h1>{{ page.expired }}</h1>
          @if (swap().refund_until; as until) {
            <p>{{ page.refundedUntil(timeOfDay(until)) }}</p>
          }
        </div>
      }
      @case ("refunding") {
        <h1>{{ page.refunding }}</h1>
        <p>{{ refundReason() }} {{ page.refundTime(swap().deposit_asset) }}</p>
      }
      @case ("refunded") {
        <div class="refunded">
          <h1>{{ page.refunded }}</h1>
          <p>{{ refundReason() }} {{ page.refundSent(swap().refund?.sent_amount + " " + swap().deposit_asset) }}</p>
        </div>
      }
      @case ("failed") {
        <div class="failed">
          <h1>{{ page.failed }}</h1>
          <p>{{ swap().reason === "below_fee" ? page.belowFee : "" }} {{ page.depositRecorded }}</p>
        </div>
      }
    }
  `,
  styleUrl: "./instruction.css",
})
export class Instruction {
  readonly swap = input.required<Swap>();
  readonly payout = input.required<string>();

  protected readonly texts = inject(Texts);
  protected readonly address = computed(() => shortenAddress(this.swap().payout_address));
  protected readonly progress = computed(() => {
    const confirmations = this.swap().confirmations;

    return `${confirmations?.count}/${confirmations?.required}`;
  });
  protected readonly timeOfDay = timeOfDay;
  protected readonly refundReason = computed(() => {
    const swap = this.swap();
    const page = this.texts.current().swapPage;

    if (swap.reason === "late_deposit") {
      return page.lateDeposit;
    }

    return page.wrongAmount(swap.refund?.received_amount ?? "", `${swap.deposit_amount} ${swap.deposit_asset}`);
  });
}
