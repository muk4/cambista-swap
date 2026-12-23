import { Component, inject } from "@angular/core";
import { Texts } from "../texts/texts";

@Component({
  selector: "app-test-network-bar",
  template: `
    @let bar = texts.current().testNetwork;
    <p>{{ bar.lead }}<strong>{{ bar.word }}</strong>{{ bar.rest }}</p>
  `,
  styles: `
    p {
      margin: 0;
      padding: 0.625rem 1rem;
      border-bottom: 1px solid var(--line);
      background: var(--surface);
      color: var(--body-ink);
      font-size: 0.875rem;
      text-align: center;
    }

    strong {
      color: var(--ink);
    }
  `,
})
export class TestNetworkBar {
  protected readonly texts = inject(Texts);
}
