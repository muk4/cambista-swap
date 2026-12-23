import { describe, expect, it } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { openForm, quoteBody, startedForm } from "../../testing/swap-form-page";
import { config } from "../config";

describe("swap form quote", () => {
  useFakeClock();

  it("starts with ETH to SOL and the amount the server gives for about 8 USD", async () => {
    const form = await openForm("en-US");
    const first = await form.question();

    expect(first.request.params.toString()).toBe("deposit_asset=ETH&payout_asset=SOL&rate_type=floating");

    await form.answer(first, quoteBody("0.0053", "0.127943999"));

    expect(form.amount.value).toBe("0.0053");
    expect(form.payout.value).toBe("≈ 0.127943");
    expect(form.limits()).toBe("From 0.00132 to 0.03299 ETH (2-50 USD)");
    expect((await form.question()).request.params.get("amount")).toBe("0.0053");
  });

  it("speaks Polish in a Polish browser", async () => {
    const form = await startedForm("pl-PL");

    expect(form.page.textContent).toContain("Nowy swap");
    expect(form.page.textContent).toContain("Wysyłasz");
    expect(form.page.textContent).toContain("Dostajesz");
    expect(form.rates()).toEqual(["Zmienny, opłata 3%", "Stały, opłata 4%"]);
    expect(form.limits()).toBe("Od 0.00132 do 0.03299 ETH (2-50 USD)");
  });

  it("shows a fixed rate without the sign for about", async () => {
    const form = await startedForm("en-US");

    expect(form.rates()).toEqual(["Floating, 3% fee", "Fixed, 4% fee"]);

    await form.chooseRate("Fixed, 4% fee");
    const asked = await form.question();

    expect(asked.request.params.get("rate_type")).toBe("fixed");
    expect(form.payout.value).toBe("");

    await form.answer(asked, quoteBody("0.0053", "0.1266"));

    expect(form.payout.value).toBe("0.1266");
  });
});

describe("swap form waiting", () => {
  useFakeClock();

  it("asks again every minute and shows the new payout", async () => {
    const form = await startedForm("en-US");

    await form.wait(59_999);
    expect(form.pending()).toEqual([]);

    await form.wait(1);
    await form.answer(await form.question(), quoteBody("0.0053", "0.13"));

    expect(form.payout.value).toBe("≈ 0.13");
  });

  it("shows the server notice while there is no answer and recovers on its own", async () => {
    const form = await openForm("en-US");

    form.health().flush("OK");
    (await form.question()).error(new ProgressEvent("error"));
    form.health().error(new ProgressEvent("error"));
    await form.wait(0);
    expect(form.page.textContent).toContain("The server is starting, this can take up to a minute.");

    await form.wait(config.serverRetryDelayMs);
    form.health().flush("OK");
    await form.answer(await form.question(), quoteBody("0.0053", "0.127943"));

    expect(form.page.textContent).not.toContain("The server is starting");
    expect(form.payout.value).toBe("≈ 0.127943");
  });
});

describe("swap form amount", () => {
  useFakeClock();

  it("rejects an amount outside the limits next to the field, and takes it back once it fits", async () => {
    const form = await startedForm("en-US");

    await form.type("1");
    await form.refuse(await form.question());

    expect(form.amount.getAttribute("aria-invalid")).toBe("true");
    expect(form.amount.getAttribute("aria-describedby")).toBe("amount-limits");
    expect(form.isRejected()).toBe(true);
    expect(form.limits()).toBe("From 0.00132 to 0.03299 ETH (2-50 USD)");
    expect(form.payout.value).toBe("");

    await form.type("0.01");
    await form.answer(await form.question(), quoteBody("0.01", "0.24"));

    expect(form.amount.getAttribute("aria-invalid")).toBe("false");
    expect(form.isRejected()).toBe(false);
  });

  it("rejects text that is not an amount without sending it", async () => {
    const form = await startedForm("en-US");

    await form.type("abc");
    const asked = await form.question();

    expect(asked.request.params.has("amount")).toBe(false);
    expect(form.isRejected()).toBe(true);

    await form.answer(asked, quoteBody("0.0053", "0.127943"));

    expect(form.amount.value).toBe("abc");
    expect(form.payout.value).toBe("");
  });

  it("does not call an empty field wrong", async () => {
    const form = await startedForm("en-US");

    await form.type("");
    await form.answer(await form.question(), quoteBody("0.0053", "0.127943"));

    expect(form.amount.value).toBe("");
    expect(form.isRejected()).toBe(false);
    expect(form.payout.value).toBe("");
    expect(form.limits()).toBe("From 0.00132 to 0.03299 ETH (2-50 USD)");
  });
});

describe("swap form typing", () => {
  useFakeClock();

  it("writes a typed comma as a dot", async () => {
    const form = await startedForm("pl-PL");

    await form.type("0,01");

    expect(form.amount.value).toBe("0.01");
    expect((await form.question()).request.params.get("amount")).toBe("0.01");
  });

  it("never lets an old answer overwrite a newer one, or shows it for another amount", async () => {
    const form = await startedForm("en-US");

    await form.type("0.01");
    expect(form.payout.value).toBe("");
    const older = await form.question();

    await form.type("0.02");
    const newer = await form.question();

    expect(older.cancelled).toBe(true);
    await form.answer(newer, quoteBody("0.02", "0.48"));
    expect(form.payout.value).toBe("≈ 0.48");
  });
});

describe("swap form assets", () => {
  useFakeClock();

  it("moves the other asset aside, so the two are never equal", async () => {
    const form = await startedForm("en-US");

    await form.choose(form.deposit, "SOL");
    expect([form.deposit.value, form.paid.value]).toEqual(["SOL", "ETH"]);
    expect((await form.question()).request.params.toString()).toBe("deposit_asset=SOL&payout_asset=ETH&rate_type=floating");

    await form.choose(form.paid, "SOL");
    expect([form.deposit.value, form.paid.value]).toEqual(["ETH", "SOL"]);
  });

  it("starts again at about 8 USD when the asset changes before the visitor has typed", async () => {
    const form = await startedForm("en-US");

    await form.choose(form.deposit, "SOL");
    expect(form.amount.value).toBe("");
    expect(form.limits()).toBe("");
    await form.answer(await form.question(), quoteBody("0.13", "0.005"));

    expect(form.amount.value).toBe("0.13");
  });

  it("keeps a typed amount when the asset changes", async () => {
    const form = await startedForm("en-US");

    await form.type("0.5");
    await form.question();

    await form.choose(form.deposit, "SOL");

    expect(form.amount.value).toBe("0.5");
    expect((await form.question()).request.params.get("amount")).toBe("0.5");
  });
});

describe("swap form refusal without limits", () => {
  useFakeClock();

  it("never writes empty limits, and keeps the ones it already knows", async () => {
    const form = await openForm("en-US");

    await form.question();

    await form.type("0.01");
    await form.refuseShape(await form.question());

    expect([form.isRejected(), form.limits()]).toEqual([true, ""]);

    await form.type("0.02");
    await form.answer(await form.question(), quoteBody("0.02", "0.48"));
    await form.type("0.03");
    await form.refuseShape(await form.question());

    expect([form.isRejected(), form.limits()]).toEqual([true, "From 0.00132 to 0.03299 ETH (2-50 USD)"]);
    expect(form.payout.value).toBe("");
  });
});
