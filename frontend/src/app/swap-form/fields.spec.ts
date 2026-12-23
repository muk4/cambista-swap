import { describe, expect, it } from "vitest";
import { cascaded } from "../../testing/cascade";
import { useFakeClock } from "../../testing/fake-clock";
import { find, startedForm } from "../../testing/swap-form-page";

const fields = ["#amount", "#deposit-asset", "#payout", "#payout-asset", "#payout-address", "#refund-address", "#network-confirmed"];

describe("Focus outline of the form fields", () => {
  useFakeClock();

  it("is visible on every field, also where PrimeNG styles the input", async () => {
    const form = await startedForm("en-US");

    const outlines = fields.map((selector) => {
      const field = find<HTMLElement>(form.page, selector);

      field.focus();

      return [selector, cascaded(field, "outline")];
    });

    expect(outlines).toEqual(fields.map((selector) => [selector, "2px solid var(--brand)"]));
  });
});
