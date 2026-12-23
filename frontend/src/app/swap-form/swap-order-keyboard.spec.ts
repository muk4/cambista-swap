import { describe, expect, it } from "vitest";
import { useFakeClock } from "../../testing/fake-clock";
import { ETH_ADDRESS, type OrderPage, orderPage, SOL_ADDRESS } from "../../testing/swap-order-page";
import { config } from "../config";

function announced(order: OrderPage): string[] {
  return [...order.page.querySelectorAll("[role=alert]")].map((alert) => alert.textContent?.trim() ?? "");
}

function focused(): string {
  return document.activeElement?.id ?? "";
}

describe("swap order by keyboard and screen reader", () => {
  useFakeClock();

  it.each(["payoutAddress", "refundAddress"] as const)("is sent by Enter in the %s field, without a new line", async (field) => {
    const order = await orderPage("en-US");
    const enter = new KeyboardEvent("keydown", { key: "Enter", cancelable: true });

    await order.fill();
    order[field].dispatchEvent(enter);
    await order.wait(0);

    expect(enter.defaultPrevented).toBe(true);
    expect(order.posts()).toHaveLength(1);
  });

  it("announces each field error and moves to the first wrong field", async () => {
    const order = await orderPage("en-US");

    await order.submit();

    expect(announced(order)).toEqual(["Enter the payout address.", "Enter the refund address.", "Confirm your wallet network."]);
    expect(focused()).toBe("payout-address");

    await order.write(order.payoutAddress, SOL_ADDRESS);
    await order.submit();

    expect(focused()).toBe("refund-address");

    await order.write(order.refundAddress, ETH_ADDRESS);
    await order.submit();

    expect(focused()).toBe("network-confirmed");
  });

  it("moves to the amount first when it is wrong, and announces it", async () => {
    const order = await orderPage("en-US");

    await order.type("");
    await order.submit();

    expect(focused()).toBe("amount");
    expect(announced(order)[0]).toBe(order.limits());
  });

  it("moves to the field the server refused", async () => {
    const order = await orderPage("en-US");

    await order.fill();
    await order.submit();
    const [request] = order.posts();

    await order.refuseWith(request as NonNullable<typeof request>, 422, "VALIDATION", ["refund_address"]);

    expect(focused()).toBe("refund-address");
    expect(announced(order)).toEqual(["Incomplete or invalid Ethereum address."]);
  });

  it("takes no more of a pasted address than the longest one needs", async () => {
    const order = await orderPage("en-US");

    expect([order.payoutAddress.maxLength, order.refundAddress.maxLength]).toEqual([config.addressMaxLength, config.addressMaxLength]);
  });
});
