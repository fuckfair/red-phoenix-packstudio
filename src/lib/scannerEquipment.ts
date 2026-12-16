import { listEquipment, type EquipmentProfile } from "./tauri";

/**
 * Built-in scanner presets mirrored from migration 0017 / standard_data seeds.
 * Used as a graceful fallback when the equipment catalog is unavailable (e.g. tests or offline UI).
 */
export const FALLBACK_SCANNER_MODELS = [
  "POP 4",
  "POP 3 Plus",
  "创想 Otter",
  "创想 Raptor",
  "先临 EinScan",
] as const;

export async function listScannerEquipment(): Promise<EquipmentProfile[]> {
  try {
    const all = await listEquipment();
    return (Array.isArray(all) ? all : []).filter(
      (item) => item.equipment_type === "scanner"
    );
  } catch {
    return [];
  }
}

export function resolveScannerModelOptions(
  profiles: EquipmentProfile[],
  currentValue?: string | null
): string[] {
  const names = profiles
    .filter((item) => item.equipment_type === "scanner")
    .map((item) => item.name.trim())
    .filter((name) => name.length > 0);
  const base = names.length > 0 ? [...names] : [...FALLBACK_SCANNER_MODELS];
  const trimmedCurrent = (currentValue ?? "").trim();
  if (trimmedCurrent && !base.includes(trimmedCurrent)) {
    base.unshift(trimmedCurrent);
  }
  // De-duplicate while preserving order
  return Array.from(new Set(base));
}

export function pickDefaultScannerModel(
  profiles: EquipmentProfile[],
  preferred?: string | null
): string {
  const options = resolveScannerModelOptions(profiles, preferred);
  const wanted = (preferred ?? "").trim();
  if (wanted && options.includes(wanted)) return wanted;
  if (options.includes("POP 4")) return "POP 4";
  return options[0] ?? "POP 4";
}
