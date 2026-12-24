import { DOCUMENT } from "@angular/common";
import { computed, Injectable, inject, signal } from "@angular/core";
import { type Dictionary, en } from "./en";
import { pl } from "./pl";

export type Language = "pl" | "en";

const dictionaries: Record<Language, Dictionary> = { pl, en };
const storageKey = "language";

function rememberedLanguage(): Language | null {
  try {
    const stored = localStorage.getItem(storageKey);

    return stored === "pl" || stored === "en" ? stored : null;
  } catch {
    return null;
  }
}

function remember(language: Language): void {
  try {
    localStorage.setItem(storageKey, language);
  } catch {
    return;
  }
}

@Injectable({ providedIn: "root" })
export class Texts {
  private readonly document = inject(DOCUMENT);
  private readonly chosen = signal<Language>("en");

  readonly language = this.chosen.asReadonly();
  readonly current = computed(() => dictionaries[this.chosen()]);

  constructor() {
    this.show(rememberedLanguage() ?? (navigator.language.toLowerCase().startsWith("pl") ? "pl" : "en"));
  }

  use(language: Language): void {
    this.show(language);
    remember(language);
  }

  private show(language: Language): void {
    this.chosen.set(language);
    this.document.documentElement.lang = language;
  }
}
