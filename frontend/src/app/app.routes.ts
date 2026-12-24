import type { Routes } from "@angular/router";
import type { PageName } from "./page-title";

export const routes: Routes = [
  { path: "", title: "newSwap" satisfies PageName, loadComponent: () => import("./swap-form/swap-form").then((form) => form.SwapForm) },
  {
    path: "example",
    title: "newSwap" satisfies PageName,
    loadComponent: () => import("./example-form/example-form").then((form) => form.ExampleForm),
  },
  { path: "swap/:id", title: "swap" satisfies PageName, loadComponent: () => import("./swap-page/swap-page").then((page) => page.SwapPage) },
  {
    path: "how-it-works",
    title: "howItWorks" satisfies PageName,
    loadComponent: () => import("./explanation/how-it-works").then((page) => page.HowItWorks),
  },
  { path: "about", title: "about" satisfies PageName, loadComponent: () => import("./explanation/about").then((page) => page.About) },
  { path: "**", redirectTo: "" },
];
