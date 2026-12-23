import type { Routes } from "@angular/router";

export const routes: Routes = [
  { path: "", loadComponent: () => import("./swap-form/swap-form").then((form) => form.SwapForm) },
  { path: "swap/:id", loadComponent: () => import("./swap-page/swap-page").then((page) => page.SwapPage) },
  { path: "**", redirectTo: "" },
];
