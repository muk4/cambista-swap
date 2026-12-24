import { Component, computed, inject, model } from "@angular/core";
import { FormsModule } from "@angular/forms";
import { SelectButton } from "primeng/selectbutton";
import { offer } from "../api/schema";
import { Texts } from "../texts/texts";
import type { RateType } from "./quotes";

@Component({
  selector: "app-rate-picker",
  imports: [FormsModule, SelectButton],
  template: `
    <span class="label" id="rate-label">{{ texts.current().swapForm.rate }}</span>
    <p-selectbutton
      ariaLabelledBy="rate-label"
      optionLabel="label"
      optionValue="value"
      [fluid]="true"
      [options]="rates()"
      [allowEmpty]="false"
      [ngModel]="rateType()"
      (ngModelChange)="rateType.set($event)"
    />
  `,
  styleUrls: ["./fields.css", "./rate-picker.css"],
})
export class RatePicker {
  readonly rateType = model.required<RateType>();

  protected readonly texts = inject(Texts);
  protected readonly rates = computed(() => {
    const form = this.texts.current().swapForm;

    return [
      { value: "floating", label: form.floating(offer.feePercent.floating) },
      { value: "fixed", label: form.fixed(offer.feePercent.fixed) },
    ];
  });
}
