// Oversee 사이트 설정. GitHub Pages 프로젝트 사이트는 /저장소이름/ 아래에 열리므로 ASTRO_BASE로 받는다.
import { defineConfig } from "astro/config";
import preact from "@astrojs/preact";

export default defineConfig({
  site: process.env.ASTRO_SITE || "https://example.github.io",
  base: process.env.ASTRO_BASE || "/",
  output: "static",
  trailingSlash: "always",
  integrations: [preact()],
  build: { format: "directory" },
});
