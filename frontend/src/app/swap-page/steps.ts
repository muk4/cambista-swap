import { Component, computed, inject, input } from "@angular/core";
import type { Swap } from "../swaps";
import { Texts } from "../texts/texts";

const stepsDone: Partial<Record<Swap["status"], number>> = Object.fromEntries([
  ["waiting_deposit", 0],
  ["confirming", 1],
  ["paying_out", 2],
  ["completed", 4],
]);

@Component({
  selector: "app-steps",
  template: `
    <ol>
      @for (step of texts.current().swapPage.steps; track $index) {
        <li [class.done]="$index < done()" [attr.aria-current]="$index === done() ? 'step' : null">{{ step }}</li>
      }
    </ol>
  `,
  styleUrl: "./steps.css",
})
export class Steps {
  readonly status = input.required<Swap["status"]>();

  protected readonly texts = inject(Texts);
  protected readonly done = computed(() => stepsDone[this.status()] ?? Number.NaN);
}
