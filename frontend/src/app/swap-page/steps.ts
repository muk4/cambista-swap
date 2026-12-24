import { Component, computed, inject, input } from "@angular/core";
import type { Swap } from "../swaps";
import { Texts } from "../texts/texts";

const stepsDone: Partial<Record<Swap["status"], number>> = Object.fromEntries([
  ["waiting_deposit", 0],
  ["confirming", 1],
  ["paying_out", 2],
  ["completed", 4],
  ["refunding", 1],
  ["refunded", 3],
]);
const confirmationsStep = 1;
const refundStep = 1;
const payoutStep = 2;

@Component({
  selector: "app-steps",
  template: `
    <ol>
      @for (step of names(); track $index) {
        <li
          [class.done]="$index < done()"
          [class.failed]="$index === done() && swap().status === 'failed'"
          [class.refunded]="$last && swap().status === 'refunded'"
          [class.expired]="$last && swap().status === 'expired'"
          [attr.aria-current]="$index === done() || ($last && swap().status === 'expired') ? 'step' : null"
        >{{ step }}</li>
      }
    </ol>
  `,
  styleUrl: "./steps.css",
})
export class Steps {
  readonly swap = input.required<Swap>();

  private readonly texts = inject(Texts);

  protected readonly names = computed(() => {
    const page = this.texts.current().swapPage;

    if (this.swap().status === "expired") {
      return page.expiredSteps;
    }

    return this.swap().refund ? page.refundSteps : page.steps;
  });
  protected readonly done = computed(() => {
    const { status, refund, received_amount: paidFor, confirmations, is_example: isExample } = this.swap();

    if (status === "failed" && isExample && confirmations === null) {
      return 0;
    }

    if (status === "failed" && refund) {
      return refundStep;
    }

    if (status === "failed") {
      return paidFor === null ? confirmationsStep : payoutStep;
    }

    return stepsDone[status] ?? Number.NaN;
  });
}
