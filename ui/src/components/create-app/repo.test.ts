import { describe, expect, it } from "vitest";
import type { RepoInspectOut } from "@/lib/api";
import {
  type ManifestFields,
  appUrlFor,
  foundFiles,
  inspectionProblem,
  isRepoUrl,
  orbitalToml,
  secretsSummary,
  slugFromRepo,
} from "./repo";

const result = (o: Partial<RepoInspectOut> = {}): RepoInspectOut => ({
  reachable: true,
  needs_credential: false,
  default_branch: "main",
  branch: "main",
  detected_type: "streamlit",
  main_file_candidates: ["app.py"],
  dependency_file: "requirements.txt",
  files_found: ["requirements.txt"],
  warnings: [],
  error: null,
  error_code: null,
  ...o,
});

describe("isRepoUrl (schemas.REPO_URL_RE)", () => {
  it.each([
    "https://github.com/acme/forecast",
    "http://git.internal/org/repo",
    "ssh://git@github.com/org/repo.git",
    "git@github.com:org/repo.git",
    "https://user:pw@host.example:8443/a/b",
  ])("takes %s", (url) => expect(isRepoUrl(url)).toBe(true));

  it.each([
    "",
    "github.com/acme/forecast",
    "https://github.com",
    "ftp://host/repo",
    "file:///tmp/repo",
    "git@github.com:-oProxyCommand",
    "https://github.com/acme/has space",
    `https://github.com/${"a".repeat(2048)}`,
  ])("refuses %j", (url) => expect(isRepoUrl(url)).toBe(false));
});

describe("slugFromRepo", () => {
  it.each([
    ["https://github.com/acme/forecast", "forecast"],
    ["https://github.com/acme/Sales_Dashboard.git", "sales-dashboard"],
    ["git@github.com:org/My.Repo.git", "my-repo"],
    ["https://github.com/acme/forecast/", "forecast"],
    ["https://github.com/acme/--odd--name--", "odd-name"],
    ["https://github.com/acme/___", ""],
    ["", ""],
    // half-typed: never the host's name
    ["https://github.com/", ""],
    ["https://github.com", ""],
    ["git@github.com:", ""],
  ])("%s → %j", (url, slug) => expect(slugFromRepo(url)).toBe(slug));

  it("keeps to 63 characters, without a trailing dash", () => {
    const slug = slugFromRepo(`https://github.com/acme/${"a".repeat(62)}-b`);
    expect(slug).toBe("a".repeat(62));
    expect(slugFromRepo(`https://github.com/acme/${"x".repeat(100)}`)).toHaveLength(63);
  });
});

describe("foundFiles", () => {
  it("names the main file and the dependency file", () => {
    expect(foundFiles(result())).toEqual(["app.py", "requirements.txt"]);
    expect(foundFiles(result({ dependency_file: null }))).toEqual(["app.py"]);
  });
  it("lists a static site's files", () => {
    expect(
      foundFiles(result({ detected_type: "static", main_file_candidates: [], files_found: ["index.html", "package.json"] })),
    ).toEqual(["index.html", "package.json"]);
  });
  it("falls back to what was found when nothing is detected", () => {
    expect(
      foundFiles(result({ detected_type: null, main_file_candidates: [], dependency_file: null, files_found: ["README.md"] })),
    ).toEqual(["README.md"]);
  });
});

describe("inspectionProblem", () => {
  const problem = (o: Partial<RepoInspectOut>, cred = false) =>
    inspectionProblem(result({ reachable: false, ...o }), cred);
  it("says each error in plain words", () => {
    expect(problem({ error_code: "auth" })).toMatch(/private .* choose a credential/);
    expect(problem({ error_code: "auth" }, true)).toMatch(/credential was refused/);
    expect(problem({ error_code: "not_found" })).toMatch(/not found/);
    expect(problem({ error_code: "host" })).toMatch(/can't be reached/);
    expect(problem({ error_code: "tls" })).toMatch(/TLS certificate/);
    expect(problem({ error_code: "host_key" })).toMatch(/SSH key/);
    expect(problem({ error_code: "timeout" })).toMatch(/didn't answer in time/);
    expect(problem({ error_code: "branch", default_branch: "master" })).toMatch(/default branch is master/);
    expect(problem({ error_code: "empty" })).toMatch(/empty/);
    expect(problem({ error_code: "other", error: "git exploded" })).toBe("git exploded");
    expect(problem({ error_code: "other", error: null })).toMatch(/couldn't be read/);
  });
});

describe("appUrlFor", () => {
  it("follows host routing", () => {
    expect(appUrlFor("forecast", { slug: "sales", url: "http://sales.apps.example.com" })).toBe(
      "forecast.apps.example.com",
    );
    expect(appUrlFor("x", { slug: "a", url: "https://a.apps.local:8443" })).toBe("x.apps.local:8443");
  });
  it("follows path routing", () => {
    expect(appUrlFor("forecast", { slug: "sales", url: "http://apps.example.com/app/sales/" })).toBe(
      "apps.example.com/app/forecast/",
    );
  });
  it("says nothing it can't tell", () => {
    expect(appUrlFor("x", undefined)).toBeNull();
    expect(appUrlFor("x", { slug: "a", url: "http://elsewhere.example.com" })).toBeNull();
  });
});

describe("secretsSummary", () => {
  it("counts keys", () => {
    expect(secretsSummary("")).toBe("secrets.toml, none yet");
    expect(secretsSummary('k = "v"')).toBe("secrets.toml, 1 key");
    expect(secretsSummary('a = 1\n[db]\nhost = "h"\n"quoted key" = 2')).toBe("secrets.toml, 3 keys");
    expect(secretsSummary("# just a comment")).toBe("secrets.toml");
  });
});

describe("orbitalToml", () => {
  const fields = (o: Partial<ManifestFields> = {}): ManifestFields => ({
    slug: "forecast",
    repoUrl: "https://github.com/acme/forecast",
    branch: "main",
    appType: "streamlit",
    mainFile: "streamlit_app.py",
    python: "3.12",
    defaultPython: "3.12",
    buildCommand: "",
    outputDir: ".",
    startCommand: "",
    healthPath: "/",
    isPublic: true,
    groups: [],
    tags: [],
    storage: "",
    credentialName: null,
    ...o,
  });

  it("writes only what isn't the default", () => {
    expect(orbitalToml(fields())).toBe(
      'slug = "forecast"\nrepo_url = "https://github.com/acme/forecast"\n',
    );
  });

  it("writes a streamlit app's settings in the manifest's keys", () => {
    expect(
      orbitalToml(
        fields({
          branch: "dev",
          mainFile: "app.py",
          isPublic: false,
          groups: ["sales", "ops"],
          tags: ["ml"],
          storage: "1Gi",
          credentialName: "team-github",
        }),
      ),
    ).toBe(
      [
        'slug = "forecast"',
        'repo_url = "https://github.com/acme/forecast"',
        'branch = "dev"',
        'main_file = "app.py"',
        "public = false",
        'allowed_groups = ["sales", "ops"]',
        'tags = ["ml"]',
        'git_credential = "team-github"',
        'storage_size = "1Gi"',
        "",
      ].join("\n"),
    );
  });

  it("writes a python app's command, quoted", () => {
    const toml = orbitalToml(
      fields({ appType: "python", startCommand: 'uvicorn main:app --root-path "/x"', healthPath: "/docs" }),
    );
    expect(toml).toContain('app_type = "python"');
    expect(toml).toContain('start_command = "uvicorn main:app --root-path \\"/x\\""');
    expect(toml).toContain('health_path = "/docs"');
    expect(toml).not.toContain("main_file");
  });

  it("writes a static site's build, never storage or Python", () => {
    const toml = orbitalToml(
      fields({ appType: "static", buildCommand: "npm run build", outputDir: "dist", storage: "1Gi", python: "3.11" }),
    );
    expect(toml).toContain('build_command = "npm run build"');
    expect(toml).toContain('output_dir = "dist"');
    expect(toml).not.toMatch(/storage_size|python_version|main_file/);
  });

  it("leaves out the groups of a public app", () => {
    expect(orbitalToml(fields({ groups: ["x"] }))).not.toContain("allowed_groups");
  });
});
