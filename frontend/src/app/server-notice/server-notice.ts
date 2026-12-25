import { Component, inject } from "@angular/core";
import { ServerStatus } from "../server-status";
import { Texts } from "../texts/texts";

@Component({
  selector: "app-server-notice",
  template: `
    <p role="status">
      @if (server.isStarting()) {
        {{ texts.current().serverStarting }}
      }
    </p>
  `,
  styles: `
    :host {
      display: block;
    }

    p {
      margin: 0;
      color: var(--faint-ink);
      font-size: 0.875rem;
    }

    p:not(:empty) {
      margin-top: 0.75rem;
    }
  `,
})
export class ServerNotice {
  protected readonly server = inject(ServerStatus);
  protected readonly texts = inject(Texts);
}
