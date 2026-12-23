import type { TurnstileApi, TurnstileOptions } from "../app/turnstile/turnstile-api";

export interface Widget {
  id: string;
  options: TurnstileOptions;
  removed: boolean;
  resets: number;
}

export interface FakeTurnstile {
  widgets: Widget[];
  answersReset: boolean;
  load(): Promise<TurnstileApi>;
}

export function fakeTurnstile(): FakeTurnstile {
  const widgets: Widget[] = [];
  let issued = 0;

  function issue(widget: Widget): void {
    issued += 1;
    widget.options.callback(`token-${issued}`);
  }

  function find(id: string): Widget {
    return widgets.find((widget) => widget.id === id) as Widget;
  }

  const api: TurnstileApi = {
    render(_container, options) {
      const widget = { id: `widget-${widgets.length + 1}`, options, removed: false, resets: 0 };

      widgets.push(widget);
      issue(widget);

      return widget.id;
    },
    reset(id) {
      find(id).resets += 1;

      if (turnstile.answersReset) {
        issue(find(id));
      }
    },
    remove(id) {
      find(id).removed = true;
    },
  };

  const turnstile: FakeTurnstile = { widgets, answersReset: true, load: () => Promise.resolve(api) };

  return turnstile;
}
