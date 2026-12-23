import { DOCUMENT } from "@angular/common";
import { computed, Injectable, inject, signal } from "@angular/core";
import { type Dictionary, en } from "./en";
import { pl } from "./pl";

export type Language = "pl" | "en";

const dictionaries: Record<Language, Dictionary> = { pl, en };

@Injectable({ providedIn: "root" })
export class Texts {
  private readonly document = inject(DOCUMENT);
  private readonly chosen = signal<Language>("en");

  readonly language = this.chosen.asReadonly();
  readonly current = computed(() => dictionaries[this.chosen()]);

  constructor() {
    this.use(navigator.language.toLowerCase().startsWith("pl") ? "pl" : "en");
  }

  use(language: Language): void {
    this.chosen.set(language);
    this.document.documentElement.lang = language;
  }
}
