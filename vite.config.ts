import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 1420,
    strictPort: true,
    watch: {
      ignored: [
        "**/.cache/**",
        "**/.venv/**",
        "**/src-tauri/**",
        "**/artifacts/**",
      ],
    },
    fs: {
      deny: [
        ".env",
        ".env.*",
        "*.{crt,pem}",
        "**/.cache/**",
        "**/.venv/**",
        "**/runtime/**",
        "**/data/**",
        "**/*.sqlite*",
      ],
    },
  },
  build: { target: "es2022", chunkSizeWarningLimit: 1200 },
  clearScreen: false,
});
