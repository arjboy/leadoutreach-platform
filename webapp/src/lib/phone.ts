// Port of leadgen/services/phone.py
const MIN_LEN = 8, MAX_LEN = 15, NATIONAL_LEN = 10;

export function normalizePhone(raw: unknown, defaultCc = "91"): string {
  if (raw === null || raw === undefined) return "";
  let digits = String(raw).replace(/\D/g, "").replace(/^0+/, "");
  if (!digits) return "";
  const cc = (defaultCc || "").replace(/\D/g, "");
  if (digits.length === NATIONAL_LEN) digits = cc + digits;
  if (digits.length < MIN_LEN || digits.length > MAX_LEN) return "";
  return digits;
}

export function displayPhone(norm: string, defaultCc = "91"): string {
  if (!norm) return "";
  const cc = (defaultCc || "").replace(/\D/g, "");
  if (cc && norm.startsWith(cc) && norm.length === cc.length + NATIONAL_LEN) {
    const n = norm.slice(cc.length);
    return `+${cc} ${n.slice(0, 5)} ${n.slice(5)}`;
  }
  return `+${norm}`;
}

export function waLink(norm: string, text = ""): string {
  if (!norm) return "";
  return `https://wa.me/${norm}` + (text ? `?text=${encodeURIComponent(text)}` : "");
}
