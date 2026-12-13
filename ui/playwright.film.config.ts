import { defineConfig } from "@playwright/test";
import screenshots from "./playwright.screenshots.config";

// The landing page's demo film (screenshots/film.spec.ts): the screenshot
// setup (playwright.screenshots.config.ts), with the demo platform at a
// film's pace (../e2e/film_platform.py: builds that take a few seconds and a
// log that grows). The spec saves screencast frames; screenshots/film.sh turns
// them into docs/images/deploy-demo.{mp4,gif}. `make docs-film` builds the
// console and runs both; see docs/DEVELOPMENT.md, "Demo film".

const [controlPlane, consoleServer] = screenshots.webServer as NonNullable<
  Extract<typeof screenshots.webServer, unknown[]>
>;

export default defineConfig({
  ...screenshots,
  testIgnore: undefined,
  testMatch: "film.spec.ts",
  outputDir: "./test-results/film",
  timeout: 180_000,
  use: { ...screenshots.use, trace: "off" },
  webServer: [
    {
      ...controlPlane,
      command: controlPlane.command.replace("local_platform.py --demo", "film_platform.py"),
    },
    consoleServer,
  ],
});
