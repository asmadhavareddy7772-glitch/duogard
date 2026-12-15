import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // Relative base ensures static builds work cleanly on GitHub Pages subpaths
  base: "./",
});

