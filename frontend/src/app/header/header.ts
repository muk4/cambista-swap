import { Component, computed, type ElementRef, inject, signal, viewChild } from "@angular/core";
import { Router, RouterLink } from "@angular/router";
import { type Language, Texts } from "../texts/texts";

@Component({
  selector: "app-header",
  imports: [RouterLink],
  template: `
    <header (keydown.escape)="dismiss()">
      <a class="brand" href="/" routerLink="/" (click)="isOpen.set(false)">
        <span class="logo" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M4 8h16m-4-4 4 4-4 4M20 16H4m4-4-4 4 4 4" />
          </svg>
        </span>
        Cambista Swap
      </a>
      <nav id="navigation" [class.open]="isOpen()">
        @for (link of links; track link.path) {
          <a href="{{ link.path }}" [routerLink]="link.path" [attr.aria-current]="section() === link.path ? 'page' : null" (click)="isOpen.set(false)">{{
            texts.current().navigation[link.name]
          }}</a>
        }
      </nav>
      <div class="languages" role="group" [attr.aria-label]="texts.current().languageSwitch">
        @for (option of languages; track option.code) {
          <button type="button" [attr.aria-pressed]="texts.language() === option.code" (click)="texts.use(option.code)">{{ option.label }}</button>
        }
      </div>
      <button
        #menu
        type="button"
        class="menu"
        aria-controls="navigation"
        [attr.aria-expanded]="isOpen()"
        [attr.aria-label]="texts.current().navigation.menu"
        (click)="isOpen.set(!isOpen())"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
          <path d="M5 7h14M5 12h14M5 17h14" />
        </svg>
      </button>
    </header>
  `,
  styleUrl: "./header.css",
})
export class Header {
  private readonly router = inject(Router);
  private readonly menu = viewChild.required<ElementRef<HTMLButtonElement>>("menu");

  protected readonly texts = inject(Texts);
  protected readonly isOpen = signal(false);
  protected readonly languages: { code: Language; label: string }[] = [
    { code: "pl", label: "PL" },
    { code: "en", label: "EN" },
  ];
  protected readonly links = [
    { path: "/", name: "swap" },
    { path: "/how-it-works", name: "howItWorks" },
    { path: "/about", name: "about" },
  ] as const;
  protected readonly section = computed(() => {
    const url = this.router.lastSuccessfulNavigation()?.finalUrl?.toString() ?? "";
    const path = url.split(/[?#]/u)[0] ?? "";

    return path.startsWith("/swap/") ? "/" : path;
  });

  protected dismiss(): void {
    if (this.isOpen()) {
      this.isOpen.set(false);
      this.menu().nativeElement.focus();
    }
  }
}
