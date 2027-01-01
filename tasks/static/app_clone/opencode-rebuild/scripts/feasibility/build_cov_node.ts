import path from "node:path"
import { Script } from "@opencode/script"
import { createSolidTransformPlugin } from "@opentui/solid/bun-plugin"
import type { BunPlugin } from "bun"
import { buildAppArchive } from "/src/opencode/packages/cli/script/app-assets"
import { bundledModelsSnapshot, modelsSnapshotPlugin } from "/src/opencode/packages/core/script/models-snapshot"

const dir = "/src/opencode/packages/cli"
process.chdir(dir)

const solidPlugin = createSolidTransformPlugin()
const modelsSnapshot = modelsSnapshotPlugin(await bundledModelsSnapshot())
const appArchive = path.join(dir, ".cache", "bun-app-archive.bin")
await Bun.write(appArchive, await buildAppArchive(Script.channel, Script.version, { skipBuild: true }))

const appAssetsPlugin: BunPlugin = {
  name: "opencode-app-assets",
  setup(build) {
    build.onResolve({ filter: /^virtual:opencode-app-assets$/ }, () => ({ path: "opencode-app-assets", namespace: "opencode" }))
    build.onLoad({ filter: /^opencode-app-assets$/, namespace: "opencode" }, () => ({
      loader: "js",
      contents: `import { readFileSync } from "node:fs"; export default () => readFileSync(${JSON.stringify(appArchive)})`,
    }))
  },
}
const rawTextPlugin: BunPlugin = {
  name: "opencode-raw-text",
  setup(build) {
    build.onLoad({ filter: /\.(txt|md)$/ }, async (args) => ({
      loader: "js",
      contents: `export default ${JSON.stringify(await Bun.file(args.path).text())}`,
    }))
  },
}
const stubPlugins: BunPlugin = {
  name: "opencode-stubs",
  setup(build) {
    build.onLoad({ filter: /ripgrep[/\\]bundled\.ts$/ }, () => ({
      loader: "js",
      contents: `export default { path: "/usr/bin/rg", sha256: "local" }`,
    }))
    build.onLoad({ filter: /persistent-pty[/\\]pty-binding\.ts$/ }, () => ({ loader: "js", contents: `export default undefined` }))
    build.onLoad({ filter: /machine[/\\]iroh-binding\.ts$/ }, () => ({ loader: "js", contents: `export default async () => undefined` }))
    build.onLoad({ filter: /filesystem[/\\]watcher-binding\.ts$/ }, () => ({ loader: "js", contents: `export default () => { throw new Error("no native watcher") }` }))
    build.onLoad({ filter: /plugin[/\\]src[/\\]runtime-modules\.ts$/ }, () => ({
      loader: "ts",
      contents: `export const resolveHostPackageRoots = () => []; export const loadRuntimeModules = () => ({})`,
    }))
    build.onLoad({ filter: /[/\\]internal[/\\]httpApi(?:Scalar|Swagger)\.js$/ }, () => ({
      loader: "js",
      contents: `export const css = ""; export const javascript = ""`,
    }))
    build.onLoad({ filter: /platform-node-shared[/\\]dist[/\\]NodeWS\.js$/ }, () => ({
      loader: "js",
      contents: `export { createWebSocketStream, extension, Receiver, Sender, subprotocol, WebSocket, WebSocketServer } from "ws"`,
    }))
  },
}

const t0 = Date.now()
const res = await Bun.build({
  entrypoints: ["./src/node/index.ts"],
  outdir: path.join(dir, "dist-cov"),
  target: "node",
  format: "esm",
  minify: false,
  sourcemap: "external",
  splitting: false,
  external: ["node-gyp", "jsonc-parser", "turndown", "@parcel/watcher*", "@lydell/node-pty*", "@ff-labs/fff*", "@yuuang/ffi-rs*", "@silvia-odwyer/photon-node*"],
  plugins: [appAssetsPlugin, rawTextPlugin, solidPlugin, stubPlugins, modelsSnapshot],
  define: {
    OPENCODE_VERSION: JSON.stringify("2.6.6"),
    OPENCODE_CLI_NAME: JSON.stringify("opencode"),
    OPENCODE_CHANNEL: JSON.stringify("latest"),
    OPENCODE_ARTIFACT: JSON.stringify("cli-node"),
    OPENCODE_LIBC: JSON.stringify("glibc"),
    FFF_LIBC: JSON.stringify("gnu"),
    "process.env.WS_NO_BUFFER_UTIL": JSON.stringify("1"),
  },
})
if (!res.success) {
  for (const l of res.logs) console.error(l)
  process.exit(1)
}
console.log(`Built in ${((Date.now() - t0) / 1000).toFixed(2)}s ->`, res.outputs.map(o => o.path))
