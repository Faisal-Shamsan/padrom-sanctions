import type { NextConfig } from "next";

const isProduction = process.env.NODE_ENV === "production";
// Where the Next.js server forwards /api/* (server side only, read at build
// and dev start). In production the reverse proxy answers /api first.
const apiProxyTarget = process.env.API_PROXY_TARGET ?? "http://localhost:8000";
// Only when the browser is told to call another origin directly
const crossOriginApi = process.env.NEXT_PUBLIC_API_URL
  ? new URL(process.env.NEXT_PUBLIC_API_URL).origin
  : "";

// Next.js inlines small scripts and styles, so 'unsafe-inline' is needed for
// both until a nonce-based policy is set up. Everything else is locked to this
// origin. Dev mode is left without a CSP: hot reload needs eval.
const contentSecurityPolicy = [
  "default-src 'self'",
  "script-src 'self' 'unsafe-inline'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self' data:",
  `connect-src 'self' ${crossOriginApi}`.trim(),
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "object-src 'none'",
].join("; ");

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "no-referrer" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
  ...(isProduction ? [{ key: "Content-Security-Policy", value: contentSecurityPolicy }] : []),
];

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // output: "standalone" produces a self-contained bundle used by the Docker image.
  // Remove this if you're not building a Docker image (e.g. deploying to Vercel).
  output: "standalone",
  poweredByHeader: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiProxyTarget}/:path*` }];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
