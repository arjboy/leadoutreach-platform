import { cloudflareTest, readD1Migrations } from "@cloudflare/vitest-pool-workers";
import { defineConfig } from "vitest/config";

export default defineConfig(async () => {
  const migrations = await readD1Migrations("./migrations");
  return {
    plugins: [
      cloudflareTest({
        wrangler: { configPath: "./wrangler.jsonc" },
        miniflare: {
          bindings: {
            TEST_MIGRATIONS: migrations,
            WEB_ORIGIN: "https://web.example.test",
            COOKIE_DOMAIN: "",
            SUPPORT_EMAIL: "support@example.test",
            RESEND_API_KEY: "",
            FROM_EMAIL: "",
            BOOTSTRAP_ADMIN_TOKEN: "test-bootstrap-secret",
            KEY_ENCRYPTION_SECRET: "test-encryption-secret",
            RAZORPAY_KEY_ID: "rzp_test_dummy",
            RAZORPAY_KEY_SECRET: "dummy_key_secret",
            RAZORPAY_WEBHOOK_SECRET: "dummy_webhook_secret",
          },
        },
      }),
    ],
    test: { setupFiles: ["./test/setup.ts"], testTimeout: 20000 },
  };
});
