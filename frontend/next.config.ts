import type { NextConfig } from "next";
import withPWAInit from "@ducanh2912/next-pwa";

const withPWA = withPWAInit({
  dest: "public",
  disable:
    process.env.PWA_DISABLED === "true" ||
    (process.env.NODE_ENV === "development" && process.env.LOCAL_FORCE_PWA_ENABLE !== "true"),
  register: true,
  cacheOnFrontEndNav: true,
  fallbacks: {
    document: "/~offline",
  },
  workboxOptions: {
    // New service workers wait until the user accepts the update prompt
    // (UpdatePrompt.tsx) instead of silently serving a mixed old/new app.
    skipWaiting: false,
    clientsClaim: true,
    runtimeCaching: [
      {
        // Read-only API data: serve fresh when online, fall back to the last
        // good response when the backend is unreachable (offline journaling).
        // The day being written, the preferences, the server settings and the session are never kept: a slow
        // server would make the page load an old copy and save against it. The list sits
        // inside the function because the function is copied into the service worker as text.
        // Nor is anything that says where the diary goes and what the memory holds.
        // An entry's earlier versions are not kept either: a restore changes them.
        urlPattern: ({ url, request }: { url: URL; request: Request }) => {
          const neverCached = ["/api/entries/by-date", "/api/entries/today", "/api/users/me", "/api/server/settings", "/api/ai/egress", "/api/ai/config", "/api/memory/", "/api/auth/"];
          return (
            request.method === "GET" &&
            url.pathname.startsWith("/api/") &&
            !neverCached.some((path) => url.pathname.startsWith(path)) &&
            !url.pathname.endsWith("/revisions")
          );
        },
        handler: "NetworkFirst",
        options: {
          cacheName: "api-cache",
          networkTimeoutSeconds: 4,
          expiration: { maxEntries: 64, maxAgeSeconds: 24 * 60 * 60 },
          cacheableResponse: { statuses: [200] },
          // An answer to a request from before the cache was last cleared belongs to someone who has signed out.
          // CLEARED_CACHE in lib/offlineCache.ts. Each function is copied as text, so none can share a helper.
          plugins: [
            {
              handlerWillStart: async ({ state }) => {
                const mark = await caches.match("/api-cache-cleared", { cacheName: "api-cache-cleared" });
                state!.cleared = await mark?.text();
              },
              cacheWillUpdate: async ({ response, state }) => {
                const mark = await caches.match("/api-cache-cleared", { cacheName: "api-cache-cleared" });
                return (await mark?.text()) === state!.cleared ? response : null;
              },
              // It can also be cleared between that look and the writing.
              cacheDidUpdate: async ({ cacheName, request, state }) => {
                const mark = await caches.match("/api-cache-cleared", { cacheName: "api-cache-cleared" });
                if ((await mark?.text()) !== state!.cleared) await (await caches.open(cacheName)).delete(request);
              },
            },
          ],
        },
      },
      {
        urlPattern: ({ request }: { request: Request }) =>
          request.destination === "image" || request.destination === "font",
        handler: "StaleWhileRevalidate",
        options: {
          cacheName: "asset-cache",
          expiration: { maxEntries: 128, maxAgeSeconds: 30 * 24 * 60 * 60 },
        },
      },
    ],
  },
});

const nextConfig: NextConfig = {
  output: 'standalone',
  // How long a request through the rewrite below may take. The default of 30 seconds ends the answers of a model
  // that runs on somebody's own machine. lib/chatAnswer.ts waits a little longer than this.
  experimental: { proxyTimeout: 15 * 60_000 },
  async headers() {
    // Nothing may stay in the browser's HTTP cache, where the Back button finds it after a sign-out. The pages
    // hold no diary text themselves, but one from that cache would not pass the middleware.
    const headers = [{ key: 'Cache-Control', value: 'no-store' }];
    return [
      { source: '/api/:path*', headers },
      { source: '/((?!_next/|.*\\.).*)', headers },
    ];
  },
  async rewrites() {
    return [
      {
        source: '/api/:path*',
        // Route any /api/ API call silently directly to the local Python FastAPI container running behind the scenes.
        destination: `${process.env.INTERNAL_BACKEND_URL || process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8000'}/api/:path*` 
      }
    ]
  }
};

export default withPWA(nextConfig);
