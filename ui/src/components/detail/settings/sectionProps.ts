import type { AppOut, Me } from "@/lib/types";
import type { FieldErrors, SettingsValues } from "./form";

/** What every editable section gets from SettingsTab, which holds the form. */
export interface SectionProps {
  app: AppOut;
  me: Me | undefined;
  values: SettingsValues;
  set: <K extends keyof SettingsValues>(key: K, value: SettingsValues[K]) => void;
  // client-side checks and the API's refusal, per field
  errors: FieldErrors;
  // viewers: the values, no way to change them
  readOnly: boolean;
}

/** A read-only input for viewers; a normal one otherwise. */
export const readOnlyInput = (readOnly: boolean) => (readOnly ? { readOnly: true } : {});
