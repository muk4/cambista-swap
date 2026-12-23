import { Component, computed, inject, input } from "@angular/core";
import type { Swap } from "../swaps";
import { Texts } from "../texts/texts";

@Component({
  selector: "app-steps",
  template: `
    <ol>
      @for (step of texts.current().swapPage.steps; track $index) {
        <li [attr.aria-current]="$index === current() ? 'step' : null">{{ step }}</li>
      }
    </ol>
  `,
  styleUrl: "./steps.css",
})
export class Steps {
  readonly status = input.required<Swap["status"]>();

  protected readonly texts = inject(Texts);
  protected readonly current = computed(() => (this.status() === "waiting_deposit" ? 0 : null));
}
