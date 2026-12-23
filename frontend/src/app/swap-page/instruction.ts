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
}
