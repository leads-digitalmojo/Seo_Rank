import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Self-hosted in Docker on our VPS (docs/10): emit a minimal standalone server.
  output: "standalone",
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
