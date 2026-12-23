import { Component, computed, inject, input } from "@angular/core";
import type { SwapEvent } from "../swaps";
import type { Dictionary } from "../texts/en";
import { Texts } from "../texts/texts";

const timeOfDay = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });

function describe(event: SwapEvent, log: Dictionary["eventLog"]): string | null {
  switch (event.type) {
    case "swap_created":
      return log.swapCreated;
    case "waiting_for_deposit": {
      const { asset = "" } = event.data;

      return log.waitingForDeposit(asset);
    }
    default:
      return null;
  }
}

@Component({
  selector: "app-event-log",
  template: `
    @let log = texts.current().eventLog;
    <header>
      <h2>{{ log.title }}</h2>
      @if (isLive()) {
        <span class="live">{{ log.live }}</span>
      }
    </header>
    <ol>
      @for (line of lines(); track line.id) {
        <li>
          <time [attr.datetime]="line.at">{{ line.time }}</time>
          <span>{{ line.text }}</span>
        </li>
      }
    </ol>
  `,
  styleUrl: "./event-log.css",
})
export class EventLog {
  readonly events = input.required<SwapEvent[]>();
  readonly isLive = input.required<boolean>();

  protected readonly texts = inject(Texts);
  protected readonly lines = computed(() => {
    const log = this.texts.current().eventLog;

    return this.events().flatMap((event) => {
      const text = describe(event, log);

      return text === null ? [] : [{ id: event.id, at: event.created_at, time: timeOfDay.format(new Date(event.created_at)), text }];
    });
  });
}
