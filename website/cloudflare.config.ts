import { defineConfig } from "cf/config";

export default defineConfig({
  worker: {
    name: "dyno-docs",
    compatibilityDate: "2026-12-24",
    domains: ["dyno.mostlyheath.com"],
    workersDev: false,
    previewUrls: false,
    assets: { notFoundHandling: "404-page" },
    observability: { enabled: true, traces: { enabled: true } },
  },
});
