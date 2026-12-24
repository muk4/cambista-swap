import { Directive, ElementRef, inject } from "@angular/core";

@Directive({ selector: "a[appPageLink]", host: { "(click)": "takeFocusAlong($event)" } })
export class PageLink {
  private readonly link = inject<ElementRef<HTMLElement>>(ElementRef);

  protected takeFocusAlong(click: MouseEvent): void {
    if (!(click.ctrlKey || click.metaKey || click.shiftKey || click.altKey)) {
      this.link.nativeElement.closest("main")?.focus({ preventScroll: true });
    }
  }
}
