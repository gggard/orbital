import { describe, expect, it } from "vitest";
import { makeApp, makeMe } from "@/test-utils/fixtures";
import {
  accessChanged,
  accessRepoUrl,
  applies,
  changedFields,
  clientErrors,
  errorFields,
  fieldChanged,
  intervalHelperText,
  patchBody,
  repoUrlError,
  saveEffect,
  savedMessage,
  valuesFor,
} from "./form";

const streamlit = makeApp();
const staticApp = makeApp({ app_type: "static", main_file: null, python_version: null });
const python = makeApp({
  app_type: "python",
  main_file: null,
  start_command: "uvicorn main:app --port $PORT",
  health_path: "/",
});
const fresh = { name: "n", username: "", token: "", privateKey: "", knownHosts: "", share: false };

describe("valuesFor / changedFields", () => {
  it("nothing has changed in the app's own values", () => {
    for (const a of [streamlit, staticApp, python]) expect(changedFields(a, valuesFor(a))).toEqual([]);
  });

  it("lists changed fields in display order", () => {
    const v = { ...valuesFor(streamlit), tags: ["x"], mainFile: "main.py", branch: "dev" };
    expect(changedFields(streamlit, v)).toEqual(["branch", "mainFile", "tags"]);
  });

  it("only counts the fields of the app's type (TYPE_FIELDS)", () => {
    const v = { ...valuesFor(streamlit), buildCommand: "npm run build", startCommand: "x", mainFile: "m.py" };
    expect(changedFields(streamlit, v)).toEqual(["mainFile"]);
    const s = { ...valuesFor(staticApp), mainFile: "m.py", buildCommand: "npm run build", outputDir: "build" };
    expect(changedFields(staticApp, s)).toEqual(["buildCommand", "outputDir"]);
    expect(applies(staticApp, "storageSize")).toBe(false);
    expect(applies(staticApp, "python")).toBe(false);
    expect(applies(python, "healthPath")).toBe(true);
    expect(applies(streamlit, "python")).toBe(true);
  });

  it("ignores spaces around the repository URL and the start command", () => {
    const repo = { ...valuesFor(streamlit), repoUrl: " https://example.com/repo.git " };
    expect(fieldChanged(streamlit, "repoUrl", repo)).toBe(false);
    const cmd = { ...valuesFor(python), startCommand: " uvicorn main:app --port $PORT " };
    expect(fieldChanged(python, "startCommand", cmd)).toBe(false);
  });

  it("keeps the app's interval while the field is blank, and only while enabled", () => {
    const a = makeApp({
      poll_enabled: true,
      poll_interval_seconds: 600,
      hibernate_enabled: true,
      hibernate_after_seconds: 3600,
    });
    const v = valuesFor(a);
    expect(v.pollMinutes).toBe("10");
    expect(v.hibernateHours).toBe("1");
    expect(changedFields(a, { ...v, pollMinutes: "", hibernateHours: "" })).toEqual([]);
    expect(changedFields(a, { ...v, pollMinutes: "15", hibernateHours: "2" })).toEqual([
      "pollMinutes",
      "hibernateHours",
    ]);
    expect(changedFields(a, { ...v, pollEnabled: false, pollMinutes: "15" })).toEqual(["pollEnabled"]);
  });

  it("treats 1024Mi as the 1Gi volume the app has", () => {
    const a = makeApp({ storage_size: "1Gi" });
    expect(fieldChanged(a, "storageSize", { ...valuesFor(a), storageSize: "1024Mi" })).toBe(false);
    expect(fieldChanged(a, "storageSize", { ...valuesFor(a), storageSize: "2Gi" })).toBe(true);
  });
});

describe("accessChanged", () => {
  it("compares the choice with the app's credential; a new one is a change", () => {
    const none = makeApp();
    const withCred = makeApp({ git_credential_id: "c1" });
    expect(accessChanged(none, { mode: "none" })).toBe(false);
    expect(accessChanged(none, { mode: "existing", id: "c1" })).toBe(true);
    expect(accessChanged(withCred, { mode: "existing", id: "c1" })).toBe(false);
    expect(accessChanged(withCred, { mode: "none" })).toBe(true);
    expect(accessChanged(withCred, { mode: "new", credential: fresh })).toBe(true);
  });

  it("is checked against the new repository once it's a URL", () => {
    const moved = { ...valuesFor(streamlit), repoUrl: " https://gitlab.com/x " };
    expect(accessRepoUrl(streamlit, moved)).toBe("https://gitlab.com/x");
    expect(accessRepoUrl(streamlit, { ...valuesFor(streamlit), repoUrl: "nope" })).toBe(streamlit.repo_url);
  });
});

describe("saveEffect", () => {
  it("rebuilds for the source fields, restarts for the health path and storage, else applies live", () => {
    const rebuilds = ["repoUrl", "branch", "mainFile", "python", "buildCommand", "outputDir", "startCommand"] as const;
    for (const k of rebuilds) expect(saveEffect([k, "tags"])).toBe("rebuild");
    expect(saveEffect(["healthPath"])).toBe("restart");
    expect(saveEffect(["storageSize", "tags"])).toBe("restart");
    expect(
      saveEffect(["tags", "access", "pollEnabled", "pollMinutes", "hibernateEnabled", "hibernateHours"]),
    ).toBe("live");
  });
});

describe("patchBody", () => {
  it("sends only the changed fields, in the API's names", () => {
    const v = {
      ...valuesFor(streamlit),
      mainFile: "main.py",
      tags: ["a"],
      hibernateEnabled: true,
      hibernateHours: "1.5",
    };
    expect(patchBody(streamlit, v, changedFields(streamlit, v))).toEqual({
      main_file: "main.py",
      tags: ["a"],
      hibernate_enabled: true,
      hibernate_after_seconds: 5400,
    });
  });

  it("trims what the API would, and sends an empty build command to clear it", () => {
    const a = makeApp({ app_type: "static", build_command: "npm run build" });
    const v = { ...valuesFor(a), buildCommand: "", repoUrl: " https://gitlab.com/x ", storageSize: "" };
    expect(patchBody(a, v, changedFields(a, v))).toEqual({ repo_url: "https://gitlab.com/x", build_command: "" });
    const p = {
      ...valuesFor(python),
      startCommand: " gradio app.py ",
      healthPath: "/h",
      pollEnabled: true,
      pollMinutes: "15",
      storageSize: " 1Gi ",
      python: "3.13",
      branch: "dev",
    };
    expect(patchBody(python, p, changedFields(python, p))).toEqual({
      branch: "dev",
      python_version: "3.13",
      start_command: "gradio app.py",
      health_path: "/h",
      poll_enabled: true,
      poll_interval_seconds: 900,
      storage_size: "1Gi",
    });
    const s = { ...valuesFor(staticApp), outputDir: "build" };
    expect(patchBody(staticApp, s, changedFields(staticApp, s))).toEqual({ output_dir: "build" });
  });
});

describe("clientErrors", () => {
  const me = makeMe({ storage_max_size: "10Gi" });
  it("checks the changed fields against the API's rules and the platform's limits", () => {
    const v = {
      ...valuesFor(python),
      repoUrl: "not a url",
      startCommand: "",
      healthPath: "nope",
      pollEnabled: true,
      pollMinutes: "2",
      hibernateEnabled: true,
      hibernateHours: "48",
      storageSize: "20Gi",
    };
    const errors = clientErrors(python, v, me);
    expect(errors.repoUrl).toMatch(/remote git URL/);
    expect(errors.startCommand).toBeTruthy();
    expect(errors.healthPath).toBeTruthy();
    expect(errors.pollMinutes).toBe("must be at least 5 min (platform minimum)");
    expect(errors.hibernateHours).toBe("must be at most 24h (platform maximum)");
    expect(errors.storageSize).toBe("at most 10Gi (platform maximum)");
  });

  it("says nothing of unchanged fields, nor of limits it doesn't know", () => {
    expect(clientErrors(python, valuesFor(python), me)).toEqual({});
    const v = {
      ...valuesFor(streamlit),
      pollEnabled: true,
      pollMinutes: "1",
      hibernateEnabled: true,
      hibernateHours: "999",
    };
    expect(clientErrors(streamlit, v, undefined)).toEqual({});
  });

  it("wants a new credential complete", () => {
    const a = makeApp({ repo_url: "https://github.com/org/x" });
    expect(clientErrors(a, { ...valuesFor(a), access: { mode: "new", credential: fresh } }, me).access).toBeTruthy();
    const complete = { mode: "new" as const, credential: { ...fresh, token: "t" } };
    expect(clientErrors(a, { ...valuesFor(a), access: complete }, me)).toEqual({});
  });
});

describe("errorFields", () => {
  it("places FastAPI's validation errors on their fields", () => {
    const detail = JSON.stringify([
      { loc: ["body", "main_file"], msg: "Value error, main_file must be a relative path" },
    ]);
    expect(errorFields(detail, ["mainFile"])).toEqual({ mainFile: "main_file must be a relative path" });
  });

  it("places the API's own messages by the field they name", () => {
    expect(errorFields("storage_size must be at most 10Gi (platform maximum)", ["storageSize", "tags"])).toEqual({
      storageSize: "storage_size must be at most 10Gi (platform maximum)",
    });
    expect(errorFields("git credential 'gh' doesn't fit the new repository", ["repoUrl", "access"])).toEqual({
      access: "git credential 'gh' doesn't fit the new repository",
    });
    // the credential kept for a new repository
    expect(errorFields("git credential 'gh' doesn't fit the new repository", ["repoUrl"])).toEqual({
      access: "git credential 'gh' doesn't fit the new repository",
    });
    expect(errorFields("git credential 'gh' failed", ["branch"])).toBeNull();
    expect(errorFields("branch 'x' not found", ["branch", "mainFile"])).toEqual({ branch: "branch 'x' not found" });
    expect(errorFields("unsupported python version '3.9'", ["python"])).toEqual({
      python: "unsupported python version '3.9'",
    });
  });

  it("leaves what names no changed field to the bar", () => {
    expect(errorFields("read-only access: your role cannot modify this app", ["mainFile"])).toBeNull();
    expect(errorFields("storage_size must be at most 10Gi", ["mainFile"])).toBeNull();
    expect(errorFields(JSON.stringify([{ loc: ["body"], msg: "bad" }]), ["mainFile"])).toBeNull();
    expect(errorFields("[]", ["mainFile"])).toBeNull();
  });
});

describe("savedMessage", () => {
  it("says what happens next", () => {
    expect(savedMessage("rebuild", undefined)).toBe("settings saved — rebuild scheduled");
    expect(savedMessage("restart", makeApp({ restart_pending: true }))).toBe("settings saved — restart scheduled");
    expect(savedMessage("restart", makeApp({ state: "sleeping" }))).toBe(
      "settings saved — the app gets them when it next starts",
    );
    expect(savedMessage("live", undefined)).toBe("settings saved");
  });
});

describe("repoUrlError / intervalHelperText", () => {
  it("checks the URL's shape", () => {
    expect(repoUrlError("")).toBe("enter the repository URL");
    expect(repoUrlError("ftp://x/y")).toMatch(/remote git URL/);
    expect(repoUrlError("git@github.com:org/x.git")).toBe("");
  });

  it("puts the error first, then the hints, then a generic hint", () => {
    expect(intervalHelperText("too low", ["platform default: 5 min"])).toBe("too low");
    expect(intervalHelperText(undefined, ["a", false, "b"])).toBe("a · b");
    expect(intervalHelperText(false, [false])).toBe("leave blank to use the platform default");
  });
});
