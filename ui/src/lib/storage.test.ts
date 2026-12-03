import { describe, expect, it } from "vitest";
import {
  quantityBytes,
  storageChanged,
  storageSizeBytes,
  storageSizeError,
  volumeDeletionWarning,
} from "./storage";
import { makeApp } from "@/test-utils/fixtures";

describe("quantityBytes", () => {
  it("reads binary and decimal suffixes, and plain bytes", () => {
    expect(quantityBytes("10Gi")).toBe(10 * 2 ** 30);
    expect(quantityBytes("1.5Ti")).toBe(1.5 * 2 ** 40);
    expect(quantityBytes("500G")).toBe(500e9);
    expect(quantityBytes("2048")).toBe(2048);
  });

  it("is null for anything else", () => {
    expect(quantityBytes("10 GB")).toBeNull();
    expect(quantityBytes("")).toBeNull();
    expect(quantityBytes("Gi")).toBeNull();
  });
});

describe("storageSizeBytes", () => {
  it("accepts what the API does: a whole size in Mi, Gi or Ti", () => {
    expect(storageSizeBytes("1Gi")).toBe(2 ** 30);
    expect(storageSizeBytes("512Mi")).toBe(512 * 2 ** 20);
    expect(storageSizeBytes(" 2Ti ")).toBe(2 * 2 ** 40);
  });

  it("refuses decimals, leading zeros, other suffixes and huge numbers", () => {
    for (const size of ["1.5Gi", "01Gi", "0Gi", "1G", "1gi", "1000000Gi", "1Gi\n2"]) {
      expect(storageSizeBytes(size), size).toBeNull();
    }
  });
});

describe("storageSizeError", () => {
  it("is empty for a valid size within the maximum", () => {
    expect(storageSizeError("1Gi", null, "10Gi")).toBe("");
    expect(storageSizeError("10Gi", null, "10Gi")).toBe("");
    expect(storageSizeError("1Gi", null, null)).toBe("");
  });

  it("explains the format", () => {
    expect(storageSizeError("1GB", null, "10Gi")).toBe("a whole size in Mi, Gi or Ti, e.g. 1Gi");
  });

  it("enforces the platform maximum, in any Kubernetes quantity", () => {
    expect(storageSizeError("11Gi", null, "10Gi")).toBe("at most 10Gi (platform maximum)");
    expect(storageSizeError("1Ti", null, "500G")).toBe("at most 500G (platform maximum)");
  });

  it("never shrinks the volume the app has", () => {
    expect(storageSizeError("512Mi", "1Gi", "10Gi")).toBe("can only grow (the volume has 1Gi)");
    expect(storageSizeError("1024Mi", "1Gi", "10Gi")).toBe("");
    expect(storageSizeError("2Gi", "1Gi", "10Gi")).toBe("");
  });
});

describe("storageChanged", () => {
  it("compares quantities, not text", () => {
    const app = makeApp({ storage_size: "1Gi" });
    expect(storageChanged(app, "1Gi")).toBe(false);
    expect(storageChanged(app, "1024Mi")).toBe(false);
    expect(storageChanged(app, "2Gi")).toBe(true);
    expect(storageChanged(app, "")).toBe(false);
  });

  it("is true for any size on an app without storage", () => {
    expect(storageChanged(makeApp(), "1Gi")).toBe(true);
    expect(storageChanged(makeApp(), "  ")).toBe(false);
  });
});

describe("volumeDeletionWarning", () => {
  it("names the volume and its data, only for an app with storage", () => {
    expect(volumeDeletionWarning(makeApp({ storage_size: "5Gi" }))).toBe(
      " This also deletes its 5Gi volume and all the data on it.",
    );
    expect(volumeDeletionWarning(makeApp())).toBe("");
  });
});
