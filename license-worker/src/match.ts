import { ctEqual } from "./util";

/** Same machine if combined id matches, or >=2 components present on both sides are equal. */
export function machinesMatch(
  storedHash: string | null,
  storedParts: Record<string, string>,
  newHash: string,
  newParts: Record<string, string>,
): boolean {
  if (storedHash && ctEqual(storedHash, newHash)) return true;
  let eq = 0;
  for (const [k, v] of Object.entries(storedParts || {})) {
    const other = (newParts || {})[k];
    if (v && other && ctEqual(String(v), String(other))) eq++;
  }
  return eq >= 2;
}
