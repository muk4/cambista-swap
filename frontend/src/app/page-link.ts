import { Directive, ElementRef, inject } from "@angular/core";

export function isOpenedElsewhere(click: MouseEvent): boolean {
  return click.ctrlKey || click.metaKey || click.shiftKey || click.altKey;
}

@Directive({ selector: "a[appPageLink]", host: { "(click)": "takeFocusAlong($event)" } })
export class PageLink {
  private readonly link = inject<ElementRef<HTMLElement>>(ElementRef);

  protected takeFocusAlong(click: MouseEvent): void {
    if (!isOpenedElsewhere(click)) {
      this.link.nativeElement.closest("main")?.focus({ preventScroll: true });
    }
  }
}
