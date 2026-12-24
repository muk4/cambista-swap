import { DOCUMENT } from "@angular/common";
import { Component, computed, inject, input } from "@angular/core";
import { shortenAddress } from "../address";
import { swapLink } from "../swap-link";
import type { Swap } from "../swaps";
import { Texts } from "../texts/texts";
import { timeOfDay } from "../time-of-day";
import { ExplorerLink } from "./explorer-link";

@Component({
  selector: "app-instruction",
  imports: [ExplorerLink],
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
          @if (swap().payment_tx_hash; as hash) {
            <app-explorer-link [asset]="swap().payout_asset" [of]="hash">{{ page.seePayout }}</app-explorer-link>
          }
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
          @if (swap().payment_tx_hash; as hash) {
            <app-explorer-link [asset]="swap().deposit_asset" [of]="hash">{{ page.seeRefund }}</app-explorer-link>
          }
        </div>
      }
      @case ("failed") {
        <div class="failed">
          <h1>{{ page.failed }}</h1>
          @if (isNotDeposited()) {
            <p>{{ texts.current().example.notDeposited }}</p>
          } @else {
            <p>{{ swap().reason === "below_fee" ? page.belowFee : "" }} {{ page.depositRecorded }}</p>
            <p>{{ page.furtherDeposits.stay }} {{ page.furtherDeposits.contact }}</p>
          }
          @if (contactLink(); as link) {
            <a [href]="link">{{ page.contact.link }}</a>
          }
        </div>
      }
    }
    @if (swap().leaves_further_deposits && swap().status !== "failed") {
      <div class="further-deposits">
        <p>{{ page.furtherDeposits.stay }} {{ contactLink() ? page.furtherDeposits.contact : "" }}</p>
        @if (contactLink(); as link) {
          <a [href]="link">{{ page.contact.link }}</a>
        }
      </div>
    }
  `,
  styleUrl: "./instruction.css",
})
export class Instruction {
  readonly swap = input.required<Swap>();
  readonly payout = input.required<string>();

  private readonly document = inject(DOCUMENT);

  protected readonly texts = inject(Texts);
  protected readonly isNotDeposited = computed(() => {
    const { is_example: isExample, reason, confirmations } = this.swap();

    return isExample && reason === "payment_failed" && confirmations === null;
  });
  protected readonly address = computed(() => shortenAddress(this.swap().payout_address));
  protected readonly progress = computed(() => {
    const confirmations = this.swap().confirmations;

    return `${confirmations?.count}/${confirmations?.required}`;
  });
  protected readonly contactLink = computed(() => {
    const { id, status, contact_email: email } = this.swap();
    const { failedSwap, furtherDeposits } = this.texts.current().swapPage.contact;
    const subject = encodeURIComponent(status === "failed" ? failedSwap : furtherDeposits);
    const link = encodeURIComponent(swapLink(id, this.document.baseURI));

    return email ? `mailto:${encodeURI(email)}?subject=${subject}&body=${link}` : null;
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
