import { Injectable } from "@angular/core";

const storageKey = "last-swap";

@Injectable({ providedIn: "root" })
export class LastSwap {
  private unsaved: string | null = null;

  read(): string | null {
    try {
      return this.unsaved ?? localStorage.getItem(storageKey);
    } catch {
      return null;
    }
  }

  remember(id: string): void {
    try {
      localStorage.setItem(storageKey, id);
      this.unsaved = null;
    } catch {
      this.unsaved = id;
    }
  }

  forget(id: string): void {
    if (this.unsaved === id) {
      this.unsaved = null;
    }

    try {
      if (localStorage.getItem(storageKey) === id) {
        localStorage.removeItem(storageKey);
      }
    } catch {
      return;
    }
  }
}
