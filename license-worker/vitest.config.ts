import { cloudflareTest, readD1Migrations } from "@cloudflare/vitest-pool-workers";
import { defineConfig } from "vitest/config";

const b64 = (bytes: number[]) => Buffer.from(bytes).toString("base64");

export default defineConfig(async () => {
  const migrations = await readD1Migrations("./migrations");
  return {
    plugins: [
      cloudflareTest({
        wrangler: { configPath: "./wrangler.jsonc" },
        miniflare: {
          bindings: {
            TEST_MIGRATIONS: migrations,
            // Deterministic TEST-ONLY secrets (same vectors as docs/LICENSE_API.md)
            SIGNING_PRIVATE_KEY: b64(Array(32).fill(7)),
            KEY_HMAC_SECRET: b64(Array.from({ length: 32 }, (_, i) => i)),
            ENGINE_KEY: b64(Array(32).fill(9)),
            ADMIN_TOKEN: "test-admin-token-0123456789abcdef",
            SUPPORT_EMAIL: "support@example.test",
            DOWNLOAD_URL: "https://example.test/download",
            RATE_IP_PER_MIN: "1000",
            RATE_KEY_PER_MIN: "1000",
          },
        },
      }),
    ],
    test: { setupFiles: ["./test/setup.ts"], testTimeout: 20000 },
  };
});
