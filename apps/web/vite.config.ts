import {defineConfig} from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  base: "/mp2/",
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    proxy: {"/mp2/api": {target: "http://127.0.0.1:8000", rewrite: p => p.replace(/^\/mp2\/api/, "")}},
  },
});
