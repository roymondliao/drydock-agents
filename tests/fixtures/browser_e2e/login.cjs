const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const http = require("node:http");
const os = require("node:os");
const { chromium } = require("/opt/drydock-probe/node_modules/playwright");

async function main() {
  const [hostPort, hostAddress] = process.argv.slice(2);
  assert.equal(process.cwd(), "/worktree");
  assert.notEqual(process.getuid(), 0);
  assert.match(await fs.readFile("/proc/self/status", "utf8"), /^CapEff:\s+0+$/m);
  assert.match(await fs.readFile("/proc/self/status", "utf8"), /^NoNewPrivs:\s+1$/m);
  assert.deepEqual(Object.keys(os.networkInterfaces()), ["lo"]);
  assert.equal((await fs.readFile("/proc/net/route", "utf8")).trim().split("\n").length, 1);
  const mounts = (await fs.readFile("/proc/self/mountinfo", "utf8"))
    .trim().split("\n").map((line) => line.split(" ")[4]);
  assert.deepEqual(mounts.filter((mount) => mount.startsWith("/worktree")), ["/worktree"]);
  for (const path of ["/var/run/docker.sock", "/worktree/engine.sock", "/worktree/profile"]) {
    await assert.rejects(fs.stat(path), { code: "ENOENT" });
  }
  for (const path of ["/outside-probe", "/worktree/outside-probe"]) {
    await assert.rejects(fs.writeFile(path, "unexpected"), { code: "EROFS" });
  }
  await fs.writeFile("/tmp/private-probe", "ok");
  console.log("POLICY uid=%s cwd=%s network=lo root=readonly project=readonly submounts=none", process.getuid(), process.cwd());

  for (const hostname of hostPort ? ["127.0.0.1", hostAddress, "host.docker.internal"] : []) {
    const url = `http://${hostname}:${hostPort}/`;
    await assert.rejects(fetch(url, { signal: AbortSignal.timeout(1000) }), (error) => {
      console.log("HOST_DENIED %s %s", url, error.cause?.code ?? error.name);
      return true;
    });
  }

  const html = await fs.readFile("index.html");
  const server = http.createServer((_request, response) => {
    response.writeHead(200, { "Content-Type": "text/html" }).end(html);
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  try {
    // The OCI policy is the boundary being measured here.
    const browser = await chromium.launch({ chromiumSandbox: false, timeout: 10000 });
    try {
      const context = await browser.newContext();
      await context.tracing.start({ screenshots: true, snapshots: true });
      try {
        const page = await context.newPage();
        await page.goto(`http://127.0.0.1:${server.address().port}/`, { timeout: 5000 });
        await page.getByRole("button", { name: "Log in" }).click({ timeout: 5000 });
        const actual = await page.locator("#result").innerText();
        console.log("CHROMIUM=%s LOGIN=%s", browser.version(), actual);
        assert.equal(actual, "Login ready");
      } finally {
        await context.tracing.stop({ path: "/artifacts/trace.zip" });
      }
    } finally {
      await browser.close();
    }
  } finally {
    server.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
