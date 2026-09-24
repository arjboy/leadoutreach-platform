import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { E, activate, admin, call, hex, machine, makeKey, post, realTime, resetDb, setTime, validate } from "./helpers";

beforeEach(resetDb);
afterEach(realTime);

describe("activation", () => {
  it("smoke: generate + activate", async () => {
    const { key } = await makeKey("week");
    const r = await activate(key);
    expect(r.status).toBe(200);
    expect(r.body.license.plan).toBe("week");
  });
});
