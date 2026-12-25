import { Injectable, signal } from "@angular/core";

@Injectable({ providedIn: "root" })
export class LastCopy {
  readonly field = signal<object | null>(null);
}
