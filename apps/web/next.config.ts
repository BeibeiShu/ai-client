import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  allowedDevOrigins: ["10.0.0.169", "*.local", "localhost"],
  devIndicators: process.env.NODE_ENV === "production" ? false : undefined,
  experimental: { useTypeScriptCli: false },
};

export default nextConfig;
