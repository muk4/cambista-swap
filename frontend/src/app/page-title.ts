import { effect, Injectable, inject, signal } from "@angular/core";
import { Title } from "@angular/platform-browser";
import { type RouterStateSnapshot, TitleStrategy } from "@angular/router";
import type { Dictionary } from "./texts/en";
import { Texts } from "./texts/texts";

const headings = {
  newSwap: (texts: Dictionary) => texts.swapForm.title,
  swap: (texts: Dictionary) => texts.navigation.swap,
  howItWorks: (texts: Dictionary) => texts.howItWorks.title,
  about: (texts: Dictionary) => texts.about.title,
};

export type PageName = keyof typeof headings;

@Injectable({ providedIn: "root" })
export class PageTitle extends TitleStrategy {
  private readonly page = signal<PageName | undefined>(undefined);

  constructor() {
    super();

    const title = inject(Title);
    const texts = inject(Texts);

    effect(() => {
      const page = this.page();

      if (page) {
        title.setTitle(`${headings[page](texts.current())} - Cambista Swap`);
      }
    });
  }

  override updateTitle(snapshot: RouterStateSnapshot): void {
    this.page.set(this.buildTitle(snapshot) as PageName | undefined);
  }
}
