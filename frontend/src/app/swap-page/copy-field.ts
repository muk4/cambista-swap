import { afterNextRender, Component, computed, DestroyRef, type ElementRef, effect, Injector, inject, input, signal, viewChild } from "@angular/core";
import { config } from "../config";
import { Texts } from "../texts/texts";
import { LastCopy } from "./last-copy";

type Outcome = "copied" | "refused" | null;

@Component({
  selector: "app-copy-field",
  templateUrl: "./copy-field.html",
  styleUrls: ["../address-field.css", "../outline-button.css", "./copy-field.css"],
})
export class CopyField {
  readonly value = input.required<string>();
  readonly button = input.required<string>();
  readonly buttonName = input<string>();
  readonly copied = input.required<string>();
  readonly refused = input.required<string>();
  readonly fieldName = input.required<string>();

  private readonly destroyRef = inject(DestroyRef);
  private readonly injector = inject(Injector);
  private readonly field = viewChild<ElementRef<HTMLTextAreaElement>>("field");
  private readonly lastCopy = inject(LastCopy);
  private readonly result = signal<Outcome>(null);

  protected readonly texts = inject(Texts);
  protected readonly outcome = computed(() => (this.lastCopy.field() === this ? this.result() : null));

  constructor() {
    effect((onCleanup) => {
      if (this.result() === "copied") {
        const hiding = setTimeout(() => this.result.set(null), config.copiedNoticeMs);

        onCleanup(() => clearTimeout(hiding));
      }
    });
  }

  protected async copy(): Promise<void> {
    this.result.set(null);

    try {
      await navigator.clipboard.writeText(this.value());
      this.show("copied");
    } catch {
      this.show("refused");

      if (!this.destroyRef.destroyed) {
        afterNextRender(() => this.offerByHand(), { injector: this.injector });
      }
    }
  }

  private show(outcome: Outcome): void {
    this.lastCopy.field.set(this);
    this.result.set(outcome);
  }

  private offerByHand(): void {
    const field = this.field()?.nativeElement;

    field?.focus();
    field?.select();
  }
}
