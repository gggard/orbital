// Persistent storage (issue #360): the sizes an app may ask for, and what the
// console says about its volume.
import type { AppOut } from "./types";

/** Where the volume is mounted in the app's container ($ORBITAL_DATA_DIR). */
export const DATA_DIR = "/data";

// what the API accepts for storage_size (schemas.STORAGE_SIZE_RE)
const STORAGE_SIZE_RE = /^([1-9]\d{0,5})(Mi|Gi|Ti)$/;

// a Kubernetes quantity's suffixes, for the platform maximum (any quantity)
const QUANTITY_RE = /^(\d+(?:\.\d+)?)(Ki|Mi|Gi|Ti|Pi|Ei|k|M|G|T|P|E)?$/;
const MULTIPLIERS: Record<string, number> = {
  "": 1,
  Ki: 2 ** 10,
  Mi: 2 ** 20,
  Gi: 2 ** 30,
  Ti: 2 ** 40,
  Pi: 2 ** 50,
  Ei: 2 ** 60,
  k: 1e3,
  M: 1e6,
  G: 1e9,
  T: 1e12,
  P: 1e15,
  E: 1e18,
};

/** A Kubernetes quantity in bytes, or null if it isn't one. */
export function quantityBytes(quantity: string): number | null {
  const m = QUANTITY_RE.exec(quantity.trim());
  return m ? Number(m[1]) * MULTIPLIERS[m[2] ?? ""] : null;
}

/** A storage_size the API accepts (e.g. "1Gi"), in bytes; else null. */
export function storageSizeBytes(size: string): number | null {
  const m = STORAGE_SIZE_RE.exec(size.trim());
  return m ? Number(m[1]) * MULTIPLIERS[m[2]] : null;
}

/** Why a storage size can't be asked for, or "" if it can: a whole size in
 *  Mi, Gi or Ti, at most the platform maximum, and never smaller than the
 *  app's volume (`current`, if it has one). */
export function storageSizeError(size: string, current: string | null, max: string | null): string {
  const bytes = storageSizeBytes(size);
  if (bytes === null) return "a whole size in Mi, Gi or Ti, e.g. 1Gi";
  const maxBytes = max === null ? null : quantityBytes(max);
  if (maxBytes !== null && bytes > maxBytes) return `at most ${max} (platform maximum)`;
  const currentBytes = current === null ? null : storageSizeBytes(current);
  if (currentBytes !== null && bytes < currentBytes)
    return `can only grow (the volume has ${current})`;
  return "";
}

/** Whether `size` would change the app's storage (1024Mi is the 1Gi it has). */
export function storageChanged(app: AppOut, size: string): boolean {
  if (size.trim() === "") return false;
  const current = app.storage_size === null ? null : storageSizeBytes(app.storage_size);
  return storageSizeBytes(size) !== current;
}

/** The sentence a delete confirmation adds for an app with a volume. */
export function volumeDeletionWarning(app: AppOut): string {
  return app.storage_size
    ? ` This also deletes its ${app.storage_size} volume and all the data on it.`
    : "";
}
