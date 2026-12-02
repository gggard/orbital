import { describe, expect, it } from "vitest";
import {
  choiceComplete,
  choiceFor,
  credentialLabel,
  emptyNewCredential,
  kindFor,
  mayDeleteCredential,
  newCredentialName,
  repoLocation,
  scopeSummary,
  usableCredentials,
} from "./gitcred";
import { makeCredential, makeMe } from "@/test-utils/fixtures";

describe("repoLocation", () => {
  it.each([
    ["https://github.com/org/repo", { transport: "https", host: "github.com" }],
    ["  https://x-access-token@GitHub.com:8443/org/repo.git ", { transport: "https", host: "github.com" }],
    ["http://git.internal/org/repo", { transport: "http", host: "git.internal" }],
    ["ssh://git@git.example.com:2222/org/repo", { transport: "ssh", host: "git.example.com" }],
    ["git@github.com:org/repo.git", { transport: "ssh", host: "github.com" }],
    ["ftp://example.com/repo", null],
    ["not a url", null],
    ["", null],
  ])("%s", (url, expected) => {
    expect(repoLocation(url)).toEqual(expected);
  });
});

describe("kindFor", () => {
  it("takes tokens over HTTPS and deploy keys over SSH, nothing over plain HTTP", () => {
    expect(kindFor("https://github.com/o/r")).toBe("https_token");
    expect(kindFor("git@github.com:o/r")).toBe("ssh_key");
    expect(kindFor("http://github.com/o/r")).toBeNull();
    expect(kindFor("")).toBeNull();
  });
});

describe("usableCredentials", () => {
  const all = [
    makeCredential({ id: "group", name: "group" }),
    makeCredential({ id: "platform", name: "platform", scope: "platform", owner_groups: [] }),
    makeCredential({ id: "gitlab", name: "gitlab", host: "gitlab.com" }),
    makeCredential({ id: "key", name: "key", kind: "ssh_key" }),
    makeCredential({ id: "free", name: "free", scope: "app", owner_groups: [] }),
    makeCredential({ id: "mine", name: "mine", scope: "app", apps: ["my-app"] }),
    makeCredential({ id: "theirs", name: "theirs", scope: "app", apps: ["other"] }),
  ];
  const ids = (url: string, slug?: string) => usableCredentials(all, url, slug).map((c) => c.id);

  it("keeps credentials of the repository's host and transport", () => {
    expect(ids("https://github.com/o/r")).toEqual(["group", "platform", "free"]);
    expect(ids("git@github.com:o/r")).toEqual(["key"]);
    expect(ids("https://GitLab.com/o/r")).toEqual(["gitlab"]);
    expect(ids("http://github.com/o/r")).toEqual([]);
  });

  it("keeps an app's own credential for that app only", () => {
    expect(ids("https://github.com/o/r", "my-app")).toEqual(["group", "platform", "free", "mine"]);
  });
});

describe("newCredentialName", () => {
  it("is the slug, or the slug with the first free number", () => {
    expect(newCredentialName("app", [])).toBe("app");
    const taken = [makeCredential({ name: "app" }), makeCredential({ name: "app-2" })];
    expect(newCredentialName("app", taken)).toBe("app-3");
    expect(newCredentialName("", [])).toBe("git");
  });
});

describe("choiceComplete", () => {
  const https = "https://github.com/o/r";
  const ssh = "git@github.com:o/r";
  const fresh = (patch = {}) => ({ mode: "new" as const, credential: { ...emptyNewCredential("n"), ...patch } });

  it("needs nothing for none or an existing credential", () => {
    expect(choiceComplete({ mode: "none" }, https)).toBe(true);
    expect(choiceComplete({ mode: "existing", id: "c1" }, https)).toBe(true);
    expect(choiceComplete({ mode: "existing", id: "" }, https)).toBe(false);
  });

  it("needs a name and the secret the repository's transport takes", () => {
    expect(choiceComplete(fresh(), https)).toBe(false);
    expect(choiceComplete(fresh({ token: " t " }), https)).toBe(true);
    expect(choiceComplete(fresh({ token: "t", name: " " }), https)).toBe(false);
    expect(choiceComplete(fresh({ token: "t" }), ssh)).toBe(false);
    expect(choiceComplete(fresh({ privateKey: "k" }), ssh)).toBe(false);
    expect(choiceComplete(fresh({ privateKey: "k", knownHosts: "h" }), ssh)).toBe(true);
    expect(choiceComplete(fresh({ token: "t" }), "http://github.com/o/r")).toBe(false);
  });
});

describe("choiceFor and labels", () => {
  it("maps an app's credential id to the selector's choice", () => {
    expect(choiceFor(null)).toEqual({ mode: "none" });
    expect(choiceFor(undefined)).toEqual({ mode: "none" });
    expect(choiceFor("c1")).toEqual({ mode: "existing", id: "c1" });
  });

  it("says what each credential is and who it's for", () => {
    expect(credentialLabel(makeCredential())).toBe("team-github — HTTPS token · groups: team");
    expect(credentialLabel(makeCredential({ scope: "platform", kind: "ssh_key" }))).toBe(
      "team-github — SSH deploy key · platform-wide",
    );
    expect(credentialLabel(makeCredential({ scope: "app" }))).toBe("team-github — HTTPS token · yours, for one app");
    expect(credentialLabel(makeCredential({ scope: "app", apps: ["a"] }))).toBe(
      "team-github — HTTPS token · this app's",
    );
  });
});

describe("scopeSummary", () => {
  it("says who may use it", () => {
    expect(scopeSummary(makeCredential({ owner_groups: ["a", "b"] }))).toBe("Apps of a, b");
    expect(scopeSummary(makeCredential({ scope: "platform" }))).toBe("Every app (platform-wide)");
    expect(scopeSummary(makeCredential({ scope: "app" }))).toBe("One app (not attached yet)");
    expect(scopeSummary(makeCredential({ scope: "app", apps: ["x"] }))).toBe("One app");
  });
});

describe("mayDeleteCredential", () => {
  const creator = makeMe({ role: "creator", groups: ["team"] });
  const group = (owner_groups: string[]) => makeCredential({ owner_groups });

  it("follows the API's rule", () => {
    expect(mayDeleteCredential(undefined, group(["team"]))).toBe(false);
    expect(mayDeleteCredential(makeMe({ role: "admin", groups: [] }), makeCredential({ scope: "platform" }))).toBe(true);
    expect(mayDeleteCredential(makeMe({ role: "viewer" }), group(["team"]))).toBe(false);
    expect(mayDeleteCredential(creator, makeCredential({ scope: "platform" }))).toBe(false);
    expect(mayDeleteCredential(creator, group(["team", "x"]))).toBe(true);
    expect(mayDeleteCredential(creator, group(["other"]))).toBe(false);
    expect(mayDeleteCredential(creator, makeCredential({ scope: "app", apps: ["a"] }))).toBe(true);
  });
});
