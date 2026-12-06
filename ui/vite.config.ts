import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss(), {
    name: "reviewer-entry",
    apply: "build",
    // The hint is added after minification; include it in the entry's cache identity.
    augmentChunkHash(chunk) { return chunk.isEntry ? "eager-entry-v1" : ""; },
    generateBundle(_options, bundle) {
      for (const chunk of Object.values(bundle)) {
        if (chunk.type === "chunk" && chunk.isEntry) {
          chunk.code = `//# allFunctionsCalledOnLoad\n${chunk.code}`;
        }
      }
    },
    transformIndexHtml: {
      order: "post",
      handler(html) {
        return html
          .replace('<script type="module" ', '<script type="module" blocking="render" fetchpriority="high" ')
          .replace('<link rel="modulepreload" ', '<link rel="modulepreload" fetchpriority="high" ');
      },
    },
  }],
  envDir: false,
  envPrefix: [],
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [{ name: "react", test: /\/node_modules\/(?:react|react-dom|scheduler)\// }],
        },
      },
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8765",
        changeOrigin: true,
      },
    },
  },
  preview: {
    host: "127.0.0.1",
    port: 4173,
    strictPort: true,
  },
});
