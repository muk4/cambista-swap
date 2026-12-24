import { DOCUMENT } from "@angular/common";
import { Component, computed, inject, input } from "@angular/core";
import { shortenAddress } from "../address";
import type { Swap } from "../swaps";
import { Texts } from "../texts/texts";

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
      @case ("refunding") {
        <h1>{{ page.refunding }}</h1>
        <p>{{ wrongAmount() }} {{ page.refundTime(swap().deposit_asset) }}</p>
      }
      @case ("refunded") {
        <div class="refunded">
          <h1>{{ page.refunded }}</h1>
          <p>{{ wrongAmount() }} {{ page.refundSent(swap().refund?.sent_amount + " " + swap().deposit_asset) }}</p>
        </div>
      }
      @case ("failed") {
        <div class="failed">
          <h1>{{ page.failed }}</h1>
          <p>{{ swap().reason === "below_fee" ? page.belowFee : "" }} {{ page.depositRecorded }}</p>
          @if (contactLink(); as link) {
            <a [href]="link">{{ page.contact.link }}</a>
          }
        </div>
      }
    }
  `,
  styleUrl: "./instruction.css",
})
export class Instruction {
  readonly swap = input.required<Swap>();
  readonly payout = input.required<string>();

  private readonly document = inject(DOCUMENT);

  protected readonly texts = inject(Texts);
  protected readonly address = computed(() => shortenAddress(this.swap().payout_address));
  protected readonly progress = computed(() => {
    const confirmations = this.swap().confirmations;

    return `${confirmations?.count}/${confirmations?.required}`;
  });
  protected readonly contactLink = computed(() => {
    const { id, contact_email: email } = this.swap();
    const subject = encodeURIComponent(this.texts.current().swapPage.contact.subject);
    const link = encodeURIComponent(new URL(`/swap/${id}`, this.document.baseURI).href);

    return email === null ? null : `mailto:${encodeURI(email)}?subject=${subject}&body=${link}`;
  });
  protected readonly wrongAmount = computed(() => {
    const swap = this.swap();

    return this.texts.current().swapPage.wrongAmount(swap.refund?.received_amount ?? "", `${swap.deposit_amount} ${swap.deposit_asset}`);
  });
}
