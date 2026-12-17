import { createHash } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import type { NextConfig } from "next";

const apiOrigin = process.env.STRUCTURALAB_API_URL || "http://127.0.0.1:8000";

// Only hash production inputs. Never read browser profiles, datasets or .env files.
function desktopBuildID() {
  const inputs = ["next.config.ts", "package.json", "package-lock.json", "tsconfig.json"];
  function collect(dir: string) {
    for (const entry of readdirSync(dir, {withFileTypes:true})) {
      const name = path.posix.join(dir, entry.name);
      if (entry.isDirectory()) collect(name);
      else if (entry.isFile() && /\.(?:tsx?|css|json|svg|png|webp|woff2?)$/.test(name)) inputs.push(name);
      else throw new Error("Unexpected frontend input: " + name);
    }
  }
  collect("app");
  const hash = createHash("sha256");
  for (const name of inputs.sort()) {
    const data = readFileSync(name);
    hash.update(name + "\0" + data.byteLength + "\0").update(data);
  }
  return "sl-" + hash.digest("hex").slice(0,24);
}

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  generateBuildId: desktopBuildID,
  experimental: { proxyClientMaxBodySize: "30mb" },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiOrigin}/api/:path*` }];
  },
};
export default nextConfig;
