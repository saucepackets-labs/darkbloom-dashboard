import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import fs from "node:fs";
import path from "node:path";

// Dev only: serve a copy of the Studio's data files and API answers from FIXTURE, so the page
// can be worked on without touching the real control server. POST /api/action is faked.
const FIXTURE = process.env.FIXTURE;
const fakeJobs = [];
const fixtures = () => ({
  name: "studio-fixtures",
  configureServer(server) { mount(server); },
  configurePreviewServer(server) { mount(server); },
});
function mount(server) {
    if (!FIXTURE) return;
    server.middlewares.use((req, res, next) => {
      const url = req.url.split("?")[0];
      const send = (file, type = "application/json") => {
        const p = path.join(FIXTURE, file);
        if (!fs.existsSync(p)) { res.statusCode = 404; return res.end("{}"); }
        res.setHeader("Content-Type", type); res.end(fs.readFileSync(p));
      };
      if (url.startsWith("/data/")) return send(url.slice(1));
      if (url === "/unpaid.json") return send("unpaid.json");
      if (req.method === "GET" && url === "/api/jobs" && fakeJobs.length) {
        const now = Date.now() / 1000;
        for (const j of fakeJobs) if (!j.finished && now - j.started > 3) Object.assign(j, { finished: now, ok: true, output: "dev fake: finished" });
        res.setHeader("Content-Type", "application/json"); return res.end(JSON.stringify({ jobs: fakeJobs.slice().reverse() }));
      }
      if (req.method === "GET" && /^\/api\/(live|me|jobs|scores)$/.test(url)) return send(`api/${url.slice(5)}.json`);
      if (req.method === "POST" && url === "/api/action") {
        res.setHeader("Content-Type", "application/json");
        if (process.env.FAKE_FAIL) { res.statusCode = 409; return res.end(JSON.stringify({ error: "BloomGauge manages Darkbloom now (dev fake)." })); }
        let body = ""; req.on("data", (c) => (body += c)); req.on("end", () => {
          const b = JSON.parse(body || "{}");
          const job = { id: "dev-" + Date.now(), action: b.action + (b.model ? " " + b.model : "") + (b.minutes ? " " + b.minutes + " min" : ""), by: "dev", started: Date.now() / 1000, finished: null, ok: null, output: "" };
          fakeJobs.push(job); res.end(JSON.stringify({ job }));
        });
        return;
      }
      next();
    });
}

export default defineConfig({
  base: "./",
  plugins: [react(), fixtures()],
  build: { outDir: "dist", assetsDir: "assets", chunkSizeWarningLimit: 900 },
});
