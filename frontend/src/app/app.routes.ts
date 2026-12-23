import type { Routes } from "@angular/router";

export const routes: Routes = [
  { path: "", loadComponent: () => import("./swap-form/swap-form").then((form) => form.SwapForm) },
  { path: "swap/:id", loadComponent: () => import("./swap-page/swap-page").then((page) => page.SwapPage) },
  { path: "how-it-works", loadComponent: () => import("./explanation/how-it-works").then((page) => page.HowItWorks) },
  { path: "about", loadComponent: () => import("./explanation/about").then((page) => page.About) },
  { path: "**", redirectTo: "" },
];
