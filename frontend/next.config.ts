import type { NextConfig } from "next";

// Vercel usa su propio empaquetado. El modo standalone se activa solo para Docker.
const nextConfig: NextConfig = process.env.DOCKER_BUILD === "true" ? { output: "standalone" } : {};

export default nextConfig;
