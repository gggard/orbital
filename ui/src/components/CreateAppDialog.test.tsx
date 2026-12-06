import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import CreateAppDialog from "./CreateAppDialog";
import { makeApp, makeCredential, makeMe } from "@/test-utils/fixtures";
import { addChip } from "@/test-utils/pickers";
import type { RepoInspectOut } from "@/lib/api";
import type { AppOut, GitCredentialOut, Me } from "@/lib/types";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const { FakeApiError } = vi.hoisted(() => ({
  FakeApiError: class extends Error {
    constructor(
      public status: number,
      detail: string,
    ) {
      super(detail);
    }
  },
}));

const createApp = vi.fn();
const cloneApp = vi.fn();
const createGitCredential = vi.fn();
const deleteGitCredential = vi.fn();
const inspectRepo = vi.fn();
let me: Me | undefined;
let apps: AppOut[] | undefined;
let credentials: GitCredentialOut[] = [];
let credentialsAsked: boolean[] = [];
vi.mock("@/lib/api", () => ({
  ApiError: FakeApiError,
  useMe: () => ({ data: me }),
  useApps: () => ({ data: apps }),
  useTags: () => ({ data: { tags: [] } }),
  useGroups: () => ({ data: { groups: ["team"] } }),
  useGitCredentials: (enabled = true) => {
    credentialsAsked.push(enabled);
    return { data: enabled ? credentials : undefined };
  },
  createApp: (...a: unknown[]) => createApp(...a),
  cloneApp: (...a: unknown[]) => cloneApp(...a),
  createGitCredential: (...a: unknown[]) => createGitCredential(...a),
  deleteGitCredential: (...a: unknown[]) => deleteGitCredential(...a),
  inspectRepo: (...a: unknown[]) => inspectRepo(...a),
}));

const FORECAST: RepoInspectOut = {
  reachable: true,
  needs_credential: false,
  default_branch: "main",
  branch: "main",
  detected_type: "streamlit",
  main_file_candidates: ["app.py", "other.py"],
  dependency_file: "requirements.txt",
  files_found: ["requirements.txt"],
  warnings: [],
  error: null,
  error_code: null,
};
const inspected = (o: Partial<RepoInspectOut> = {}): RepoInspectOut => ({ ...FORECAST, ...o });

const deploy = () => screen.getByRole("button", { name: /^deploy/i });
const nameInput = () => screen.getByLabelText(/^name/i);
const urlInput = () => screen.getByLabelText(/git repository url/i);
const repoCheck = () => document.getElementById("new-app-repo-check") as HTMLElement;

function fillRequired(slug = "new-app", url = "  https://github.com/org/repo  ") {
  fireEvent.change(nameInput(), { target: { value: slug } });
  fireEvent.change(urlInput(), { target: { value: url } });
}

// type a URL and leave the field: the check starts at once
async function enterRepo(url: string) {
  fireEvent.change(urlInput(), { target: { value: url } });
  fireEvent.blur(urlInput());
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
}

const typeCard = (name: RegExp | string) => screen.getByRole("radio", { name });

beforeEach(() => {
  createApp.mockReset().mockResolvedValue(makeApp({ id: "new-id" }));
  cloneApp.mockReset().mockResolvedValue(makeApp({ id: "clone-id" }));
  createGitCredential.mockReset().mockResolvedValue(makeCredential({ id: "new-cred", scope: "app" }));
  deleteGitCredential.mockReset().mockResolvedValue({ status: "deleted" });
  // unanswered unless a test says otherwise: the form never waits for it
  inspectRepo.mockReset().mockReturnValue(new Promise(() => {}));
  push.mockReset();
  me = makeMe();
  apps = undefined;
  credentials = [];
  credentialsAsked = [];
});
afterEach(() => vi.useRealTimers());

// a summary row, expanded
function openRow(name: RegExp) {
  const summary = screen.getByRole("button", { name });
  if (summary.getAttribute("aria-expanded") === "false") fireEvent.click(summary);
}

const access = () => {
  openRow(/^repository access/i);
  return screen.getByRole("combobox", { name: /repository access/i });
};

function pickAccess(label: RegExp | string) {
  fireEvent.mouseDown(access());
  fireEvent.click(within(screen.getByRole("listbox")).getByText(label));
}

describe("CreateAppDialog", () => {
  it("renders and fetches nothing while closed (the apps page keeps it mounted)", () => {
    render(<CreateAppDialog open={false} onClose={vi.fn()} />);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(credentialsAsked.every((asked) => !asked)).toBe(true);
    expect(inspectRepo).not.toHaveBeenCalled();
  });

  it("puts the repository first and says why Deploy is disabled", () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    expect(screen.getByText("Deploy a new app")).toBeInTheDocument();
    expect(urlInput()).toHaveFocus();
    expect(deploy()).toBeDisabled();
    expect(screen.getByText("Enter the repository URL")).toBeInTheDocument();

    fireEvent.change(urlInput(), { target: { value: "github.com/org/repo" } });
    expect(screen.getByText("The repository URL isn't a remote git URL")).toBeInTheDocument();
    fireEvent.blur(urlInput());
    expect(screen.getByText(/a remote git URL: https:\/\/host\/org\/repo/)).toBeInTheDocument();

    fireEvent.change(urlInput(), { target: { value: "https://github.com/org/repo" } });
    // the name comes from the repository
    expect(nameInput()).toHaveValue("repo");
    expect(screen.getByText(/name filled in from the repository/)).toBeInTheDocument();
    expect(deploy()).toBeEnabled();
    expect(deploy()).toHaveTextContent("Deploy repo");

    fireEvent.change(nameInput(), { target: { value: "Bad_Slug" } });
    expect(nameInput()).toHaveValue("bad_slug");
    expect(screen.getByText("lowercase letters, digits and dashes only")).toBeInTheDocument();
    expect(deploy()).toBeDisabled();
    fireEvent.change(nameInput(), { target: { value: "" } });
    expect(screen.getByText("Enter a name")).toBeInTheDocument();
    expect(nameInput()).toHaveValue(""); // edited: not filled in again
  });

  it("creates a public streamlit app with secrets and opens it", async () => {
    const onClose = vi.fn();
    render(<CreateAppDialog open onClose={onClose} />);
    fillRequired();
    fireEvent.click(screen.getByRole("button", { name: /branch, tags & storage/i }));
    fireEvent.change(screen.getByLabelText("Branch"), { target: { value: "  " } });
    fireEvent.click(screen.getByRole("button", { name: /secrets/i }));
    fireEvent.change(screen.getByPlaceholderText(/api_key/), { target: { value: 'k = "v"\n' } });
    expect(screen.getByText("secrets.toml, 1 key")).toBeInTheDocument();
    addChip("Tags", "demo");
    expect(screen.getByText(/· 1 tag/)).toBeInTheDocument();
    expect(deploy()).toHaveTextContent("Deploy new-app");
    fireEvent.click(deploy());

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/apps/new-id"));
    expect(onClose).toHaveBeenCalled();
    expect(createApp).toHaveBeenCalledWith({
      slug: "new-app",
      repo_url: "https://github.com/org/repo",
      branch: "main",
      app_type: "streamlit",
      main_file: "streamlit_app.py",
      python_version: "3.12",
      public: true,
      allowed_groups: [],
      tags: ["demo"],
      secrets_toml: 'k = "v"',
    });
  });

  it("submits with Enter in a text field once valid, but not from a picker", async () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fireEvent.keyDown(urlInput(), { key: "Enter" });
    expect(createApp).not.toHaveBeenCalled(); // not valid yet
    fillRequired();
    addChip("Tags", "demo"); // Enter in the picker adds the chip
    expect(createApp).not.toHaveBeenCalled();
    fireEvent.keyDown(nameInput(), { key: "Enter" });
    await vi.waitFor(() => expect(createApp).toHaveBeenCalledTimes(1));
    expect(createApp.mock.calls[0][0]).toMatchObject({ slug: "new-app", tags: ["demo"] });
  });

  it("offers persistent storage only where the platform does", () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    expect(screen.queryByLabelText(/persistent storage/i)).not.toBeInTheDocument();
    expect(screen.getByText("main · no tags")).toBeInTheDocument();
  });

  it("creates a streamlit app with a volume, within the platform maximum", async () => {
    me = makeMe({ storage_enabled: true, storage_max_size: "5Gi" });
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired();
    expect(screen.getByText("main · no tags · no volume")).toBeInTheDocument();
    const storage = screen.getByLabelText(/persistent storage/i);
    expect(screen.getByText(/up to 5Gi/)).toBeInTheDocument();

    fireEvent.change(storage, { target: { value: "8Gi" } });
    expect(screen.getAllByText(/at most 5Gi \(platform maximum\)/).length).toBeGreaterThan(0);
    expect(screen.getByText("Fix the storage size under Branch, tags & storage")).toBeInTheDocument();
    expect(deploy()).toBeDisabled();
    fireEvent.change(storage, { target: { value: "1.5Gi" } });
    expect(screen.getAllByText(/a whole size in Mi, Gi or Ti/).length).toBeGreaterThan(0);
    expect(deploy()).toBeDisabled();

    fireEvent.change(storage, { target: { value: " 2Gi " } });
    expect(screen.getByText("main · no tags · 2Gi volume")).toBeInTheDocument();
    expect(deploy()).toBeEnabled();
    fireEvent.click(deploy());
    await vi.waitFor(() => expect(createApp).toHaveBeenCalled());
    expect(createApp.mock.calls[0][0]).toMatchObject({ app_type: "streamlit", storage_size: "2Gi" });
  });

  it("creates a private static site restricted to groups, without storage or secrets", async () => {
    me = makeMe({ storage_enabled: true });
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired("site");
    fireEvent.change(screen.getByLabelText(/persistent storage/i), { target: { value: "1Gi" } });

    fireEvent.click(typeCard("Static site"));
    expect(typeCard("Static site")).toBeChecked();
    expect(screen.queryByLabelText("Main file")).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/persistent storage/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /secrets/i })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Output directory"), { target: { value: " " } });

    expect(screen.queryByLabelText("Allowed groups")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: "Only some groups" }));
    addChip("Allowed groups", "team");
    fireEvent.click(deploy());

    await vi.waitFor(() => expect(createApp).toHaveBeenCalled());
    const body = createApp.mock.calls[0][0];
    expect(body).toMatchObject({
      slug: "site",
      app_type: "static",
      build_command: undefined,
      output_dir: ".",
      public: false,
      allowed_groups: ["team"],
      secrets_toml: undefined,
    });
    expect(body.storage_size).toBeUndefined();
    expect(body.main_file).toBeUndefined();
  });

  it("creates a python web app from a framework template", async () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired("api");
    fireEvent.click(typeCard("Python web app"));
    expect(screen.queryByLabelText("Main file")).not.toBeInTheDocument();
    // Gradio first, its command filled in
    expect(screen.getByRole("textbox", { name: /start command/i })).toHaveValue(
      "env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT python app.py",
    );
    fireEvent.mouseDown(screen.getByRole("combobox", { name: /framework/i }));
    fireEvent.click(within(screen.getByRole("listbox")).getByText("FastAPI"));
    expect(screen.getByText(/main\.py defines app = FastAPI\(\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /secrets/i }));
    expect(screen.getByText(/\$ORBITAL_SECRETS_FILE/)).toBeInTheDocument();
    fireEvent.click(deploy());

    await vi.waitFor(() => expect(createApp).toHaveBeenCalled());
    expect(createApp.mock.calls[0][0]).toMatchObject({
      slug: "api",
      app_type: "python",
      start_command: "uvicorn main:app --host 0.0.0.0 --port $PORT",
      health_path: "/docs",
      python_version: "3.12",
    });
    expect(createApp.mock.calls[0][0].main_file).toBeUndefined();
  });

  it("takes a custom command, and says what the API would refuse", () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired("api");
    fireEvent.click(typeCard("Python web app"));
    const command = screen.getByRole("textbox", { name: /start command/i });
    fireEvent.change(command, { target: { value: "  " } });
    expect(screen.getByText("a start command is required")).toBeInTheDocument();
    expect(screen.getByText("Fix the start command")).toBeInTheDocument();
    expect(deploy()).toBeDisabled();
    fireEvent.change(command, { target: { value: "--port 1" } });
    expect(screen.getByText(/not an option/)).toBeInTheDocument();
    fireEvent.change(command, { target: { value: "python serve.py" } });
    expect(screen.getByRole("combobox", { name: /framework/i })).toHaveTextContent("Other (custom command)");
    fireEvent.change(screen.getByRole("textbox", { name: /health check path/i }), { target: { value: "healthz" } });
    expect(screen.getByText(/a URL path starting with/)).toBeInTheDocument();
    expect(deploy()).toBeDisabled();
    fireEvent.change(screen.getByRole("textbox", { name: /health check path/i }), { target: { value: "/healthz" } });
    expect(deploy()).toBeEnabled();
  });

  it("forces private apps when the platform restricts publishing", async () => {
    me = makeMe({ can_publish: false });
    render(<CreateAppDialog open onClose={vi.fn()} />);
    expect(screen.getByRole("radio", { name: "Anyone with the link" })).toBeDisabled();
    expect(screen.getByRole("radio", { name: "Only some groups" })).toBeChecked();
    expect(screen.getByText(/public sharing is restricted/i)).toBeInTheDocument();
    expect(screen.getByLabelText("Allowed groups")).toBeInTheDocument();

    fillRequired();
    fireEvent.click(deploy());
    await vi.waitFor(() => expect(createApp).toHaveBeenCalled());
    expect(createApp.mock.calls[0][0]).toMatchObject({ public: false, allowed_groups: [] });
  });

  it("shows the API error and stays open", async () => {
    createApp.mockRejectedValue(new Error("slug already taken"));
    const onClose = vi.fn();
    render(<CreateAppDialog open onClose={onClose} />);
    fillRequired();
    fireEvent.click(deploy());
    expect(await screen.findByText("slug already taken")).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("previews the app's URL from the platform's other apps", () => {
    apps = [makeApp({ slug: "sales", url: "http://sales.apps.example.com" })];
    render(<CreateAppDialog open onClose={vi.fn()} />);
    expect(screen.getByText("<name>.apps.example.com")).toBeInTheDocument();
    fireEvent.change(urlInput(), { target: { value: "https://github.com/acme/forecast" } });
    expect(screen.getByText("forecast.apps.example.com")).toBeInTheDocument();
  });

  it("says the apps domain plainly when no app shows it", () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fireEvent.change(urlInput(), { target: { value: "https://github.com/acme/forecast" } });
    expect(screen.getByText("forecast.<apps domain>")).toBeInTheDocument();
  });

  it("shows the equivalent orbital.toml, with what isn't the default", () => {
    credentials = [makeCredential({ id: "c1", name: "team-github" })];
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired("forecast", "https://github.com/acme/forecast");
    fireEvent.change(screen.getByLabelText("Main file"), { target: { value: "app.py" } });
    pickAccess(/^team-github/);
    const link = screen.getByRole("button", { name: "orbital.toml" });
    expect(link).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(link);
    expect(link).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByLabelText("orbital.toml").textContent).toBe(
      [
        'slug = "forecast"',
        'repo_url = "https://github.com/acme/forecast"',
        'main_file = "app.py"',
        'git_credential = "team-github"',
        "",
      ].join("\n"),
    );
    const writeText = vi.fn();
    Object.assign(navigator, { clipboard: { writeText } });
    fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    expect(writeText).toHaveBeenCalledWith(screen.getByLabelText("orbital.toml").textContent);
    expect(screen.getByRole("button", { name: "Copied" })).toBeInTheDocument();
  });

  it("deploys a private repository with a credential that fits it", async () => {
    credentials = [
      makeCredential({ id: "c1", name: "team-github" }),
      makeCredential({ id: "c2", name: "gitlab", host: "gitlab.com" }),
      makeCredential({ id: "c3", name: "deploy-key", kind: "ssh_key" }),
      makeCredential({ id: "c4", name: "other-app", scope: "app", apps: ["other"] }),
    ];
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired();
    fireEvent.mouseDown(access());
    const options = within(screen.getByRole("listbox"));
    // only github.com HTTPS tokens that aren't another app's
    expect(options.getByText(/^team-github/)).toBeInTheDocument();
    expect(options.queryByText(/^gitlab/)).not.toBeInTheDocument();
    expect(options.queryByText(/^deploy-key/)).not.toBeInTheDocument();
    expect(options.queryByText(/^other-app/)).not.toBeInTheDocument();
    fireEvent.click(options.getByText(/^team-github/));
    expect(screen.getByRole("button", { name: /repository access team-github/i })).toBeInTheDocument();
    fireEvent.click(deploy());

    await vi.waitFor(() => expect(createApp).toHaveBeenCalled());
    expect(createApp.mock.calls[0][0]).toMatchObject({ git_credential_id: "c1" });
    expect(createGitCredential).not.toHaveBeenCalled();
  });

  it("creates a new token credential for the app, then the app", async () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired();
    pickAccess("New credential…");
    expect(screen.getByLabelText("Credential name")).toHaveValue("new-app");
    expect(deploy()).toBeDisabled(); // no token yet
    expect(screen.getByText("Finish the new credential under Repository access")).toBeInTheDocument();
    expect(screen.getByText("new credential new-app, not finished")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Token"), { target: { value: " ghp_secret " } });
    fireEvent.click(deploy());

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/apps/new-id"));
    expect(createGitCredential).toHaveBeenCalledWith({
      name: "new-app",
      kind: "https_token",
      host: "github.com",
      scope: "app",
      token: "ghp_secret",
    });
    expect(createApp.mock.calls[0][0]).toMatchObject({ git_credential_id: "new-cred" });
  });

  it("creates a shared deploy key for an SSH repository", async () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired("ssh-app", "git@github.com:org/repo.git");
    pickAccess("New credential…");
    expect(screen.queryByLabelText("Token")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Private key"), { target: { value: "KEY" } });
    fireEvent.change(screen.getByLabelText("Known hosts"), { target: { value: "github.com ssh-ed25519 AAAA" } });
    fireEvent.click(screen.getByLabelText(/share with my groups/i));
    fireEvent.click(deploy());

    await vi.waitFor(() => expect(createApp).toHaveBeenCalled());
    expect(createGitCredential).toHaveBeenCalledWith({
      name: "ssh-app",
      kind: "ssh_key",
      host: "github.com",
      scope: "group",
      owner_groups: ["team"],
      private_key: "KEY",
      known_hosts: "github.com ssh-ed25519 AAAA",
    });
  });

  it("deletes the new credential again when the app can't be created", async () => {
    createApp.mockRejectedValue(new Error("repository access test with git credential 'new-app' failed"));
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired();
    pickAccess("New credential…");
    fireEvent.change(screen.getByLabelText("Token"), { target: { value: "ghp_wrong" } });
    fireEvent.click(deploy());

    expect(await screen.findByText(/access test .* failed/)).toBeInTheDocument();
    expect(deleteGitCredential).toHaveBeenCalledWith("new-cred");
  });

  it("offers no sharing to a user without groups", () => {
    me = makeMe({ groups: [] });
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired();
    pickAccess("New credential…");
    expect(screen.getByLabelText("Token")).toBeInTheDocument();
    expect(screen.queryByLabelText(/share with my groups/i)).not.toBeInTheDocument();
  });

  it("offers no credential for a plain http:// repository", () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fireEvent.change(urlInput(), { target: { value: "http://git.internal/org/repo" } });
    expect(screen.getByText(/never sent in clear text/)).toBeInTheDocument();
    fireEvent.mouseDown(access());
    expect(within(screen.getByRole("listbox")).getByText("New credential…")).toHaveAttribute(
      "aria-disabled",
      "true",
    );
  });
});

describe("CreateAppDialog's repository check (issue #406)", () => {
  it("fills in what the repository says, and marks the detected type", async () => {
    inspectRepo.mockResolvedValue(inspected({ default_branch: "trunk", branch: "trunk" }));
    render(<CreateAppDialog open onClose={vi.fn()} />);
    await enterRepo("https://github.com/acme/forecast");

    expect(inspectRepo).toHaveBeenCalledTimes(1);
    expect(inspectRepo.mock.calls[0][0]).toEqual({ repo_url: "https://github.com/acme/forecast" });
    expect(repoCheck()).toHaveTextContent(
      "Reachable · public · branch trunk · found app.py and requirements.txt",
    );
    expect(repoCheck()).toHaveAttribute("role", "status");
    expect(typeCard("Streamlit (detected)")).toBeChecked();
    expect(nameInput()).toHaveValue("forecast");
    expect(screen.getByLabelText("Main file")).toHaveValue("app.py");
    expect(screen.getByLabelText("Branch")).toHaveValue("trunk");
    expect(screen.getByText("not needed: public repository")).toBeInTheDocument();
    fireEvent.click(deploy());
    await vi.waitFor(() => expect(createApp).toHaveBeenCalled());
    expect(createApp.mock.calls[0][0]).toMatchObject({
      slug: "forecast",
      branch: "trunk",
      app_type: "streamlit",
      main_file: "app.py",
    });
  });

  it("preselects a detected static site, and lists what it found", async () => {
    inspectRepo.mockResolvedValue(
      inspected({
        detected_type: "static",
        main_file_candidates: [],
        dependency_file: null,
        files_found: ["index.html", "package.json"],
      }),
    );
    render(<CreateAppDialog open onClose={vi.fn()} />);
    await enterRepo("https://github.com/acme/handbook");
    expect(repoCheck()).toHaveTextContent("found index.html and package.json");
    expect(typeCard("Static site (detected)")).toBeChecked();
    expect(screen.getByLabelText("Output directory")).toBeInTheDocument();
  });

  it("never overrides what the user set", async () => {
    inspectRepo.mockResolvedValue(inspected({ detected_type: "python", main_file_candidates: ["app.py"] }));
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fireEvent.change(nameInput(), { target: { value: "mine" } });
    fireEvent.click(typeCard("Static site"));
    await enterRepo("https://github.com/acme/pricing-api");
    expect(nameInput()).toHaveValue("mine");
    expect(typeCard("Static site")).toBeChecked();
    expect(typeCard("Python web app (detected)")).not.toBeChecked();
  });

  it("keeps an edited main file and branch, and inspects the branch asked for", async () => {
    inspectRepo.mockResolvedValue(inspected());
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Main file"), { target: { value: "src/ui.py" } });
    fireEvent.change(screen.getByLabelText("Branch"), { target: { value: "dev" } });
    await enterRepo("https://github.com/acme/forecast");
    expect(inspectRepo.mock.calls[0][0]).toEqual({
      repo_url: "https://github.com/acme/forecast",
      branch: "dev",
    });
    expect(screen.getByLabelText("Main file")).toHaveValue("src/ui.py");
    expect(screen.getByLabelText("Branch")).toHaveValue("dev");
  });

  it("asks for a credential when the repository is private, then checks with it", async () => {
    credentials = [makeCredential({ id: "c1", name: "team-github" })];
    inspectRepo.mockResolvedValueOnce(
      inspected({
        reachable: false,
        needs_credential: true,
        detected_type: null,
        error_code: "auth",
        error: "the repository is private",
      }),
    );
    render(<CreateAppDialog open onClose={vi.fn()} />);
    expect(screen.getByRole("button", { name: /^repository access/i })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    await enterRepo("https://github.com/acme/private-models");
    expect(repoCheck()).toHaveTextContent(/This repository is private .* choose a credential/);
    expect(screen.getByText("needed: the repository asks for a credential")).toBeInTheDocument();
    expect(screen.getByText(/The repository asks for a credential: choose one/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /repository access needed/i })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    // the check never blocks the deploy
    expect(deploy()).toBeEnabled();

    inspectRepo.mockResolvedValueOnce(inspected({ needs_credential: true }));
    pickAccess(/^team-github/);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(inspectRepo).toHaveBeenLastCalledWith(
      { repo_url: "https://github.com/acme/private-models", git_credential_id: "c1" },
      expect.any(AbortSignal),
    );
    expect(repoCheck()).toHaveTextContent("Reachable · private · branch main");
  });

  it("says what went wrong in plain words, and lists warnings", async () => {
    inspectRepo.mockResolvedValueOnce(
      inspected({ reachable: false, detected_type: null, error_code: "not_found", error: "nope" }),
    );
    render(<CreateAppDialog open onClose={vi.fn()} />);
    await enterRepo("https://github.com/acme/missing");
    expect(repoCheck()).toHaveTextContent("Repository not found. Check the URL");
    expect(deploy()).toBeEnabled();

    inspectRepo.mockResolvedValueOnce(inspected({ warnings: ["a Pipfile isn't supported: add requirements.txt"] }));
    await enterRepo("https://github.com/acme/pipfile");
    expect(repoCheck()).toHaveTextContent("a Pipfile isn't supported: add requirements.txt");
  });

  it("says nothing was detected", async () => {
    inspectRepo.mockResolvedValue(
      inspected({ detected_type: null, main_file_candidates: [], dependency_file: null, files_found: [] }),
    );
    render(<CreateAppDialog open onClose={vi.fn()} />);
    await enterRepo("https://github.com/acme/readme");
    expect(repoCheck()).toHaveTextContent("no app type detected: choose one below");
    expect(screen.queryByText("detected")).not.toBeInTheDocument();
    expect(typeCard("Streamlit")).toBeChecked();
  });

  it("is quiet when it can't check, and the deploy still works", async () => {
    inspectRepo.mockRejectedValue(new FakeApiError(429, "rate limited"));
    render(<CreateAppDialog open onClose={vi.fn()} />);
    await enterRepo("https://github.com/acme/forecast");
    expect(repoCheck()).toHaveTextContent("Couldn't check the repository right now.");
    fireEvent.click(deploy());
    await vi.waitFor(() => expect(createApp).toHaveBeenCalled());
  });

  it("shows progress while it checks, without blocking the form", async () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    await enterRepo("https://github.com/acme/slow");
    expect(repoCheck()).toHaveTextContent("Checking the repository…");
    expect(deploy()).toBeEnabled();
  });

  it("never checks an invalid URL, and waits for typing to pause", async () => {
    vi.useFakeTimers();
    inspectRepo.mockResolvedValue(inspected());
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fireEvent.change(urlInput(), { target: { value: "https://github" } });
    fireEvent.change(urlInput(), { target: { value: "github.com/acme/forecast" } });
    await act(async () => vi.advanceTimersByTime(2000));
    expect(inspectRepo).not.toHaveBeenCalled();

    fireEvent.change(urlInput(), { target: { value: "https://github.com/acme/fore" } });
    await act(async () => vi.advanceTimersByTime(300));
    fireEvent.change(urlInput(), { target: { value: "https://github.com/acme/forecast" } });
    await act(async () => vi.advanceTimersByTime(599));
    expect(inspectRepo).not.toHaveBeenCalled();
    await act(async () => vi.advanceTimersByTime(1));
    expect(inspectRepo).toHaveBeenCalledTimes(1);
    expect(inspectRepo.mock.calls[0][0].repo_url).toBe("https://github.com/acme/forecast");
  });
});

describe("CreateAppDialog as a clone (issue #385)", () => {
  const source = () =>
    makeApp({
      id: "src-id",
      slug: "sales",
      repo_url: "https://github.com/org/sales",
      branch: "dev",
      main_file: "app/main.py",
      tags: ["ml"],
      storage_size: "1Gi",
      git_credential_id: "cred-1",
      git_credential_name: "sales-gh",
      url: "http://sales.apps.example.com",
    });
  const cloneButton = () => screen.getByRole("button", { name: /^clone/i });

  it("starts from the source's settings, with an empty name", () => {
    me = makeMe({ storage_enabled: true });
    render(<CreateAppDialog open onClose={vi.fn()} source={source()} />);
    expect(screen.getByText("Clone sales")).toBeInTheDocument();
    expect(nameInput()).toHaveValue("");
    expect(urlInput()).toHaveValue("https://github.com/org/sales");
    expect(screen.getByLabelText("Branch")).toHaveValue("dev");
    expect(screen.getByLabelText("Main file")).toHaveValue("app/main.py");
    expect(screen.getByLabelText(/persistent storage/i)).toHaveValue("1Gi");
    expect(access()).toHaveTextContent(/sales-gh — as sales/);
    expect(screen.getByText("sales-gh, as sales")).toBeInTheDocument();
    expect(screen.getByLabelText(/copy the secrets of sales/i)).toBeChecked();
    expect(screen.queryByRole("button", { name: /^secrets/i })).not.toBeInTheDocument();
    expect(screen.getByText("<name>.apps.example.com")).toBeInTheDocument();
    expect(cloneButton()).toBeDisabled();
  });

  it("checks the repository with the source's credential, and keeps the source's settings", async () => {
    inspectRepo.mockResolvedValue(inspected({ detected_type: "static" }));
    render(<CreateAppDialog open onClose={vi.fn()} source={source()} />);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 700));
    });
    expect(inspectRepo.mock.calls[0][0]).toEqual({
      repo_url: "https://github.com/org/sales",
      branch: "dev",
      git_credential_id: "cred-1",
    });
    expect(typeCard("Streamlit")).toBeChecked();
    expect(nameInput()).toHaveValue("");
  });

  it("clones with the source's secrets and credential", async () => {
    me = makeMe({ storage_enabled: true });
    const onClose = vi.fn();
    render(<CreateAppDialog open onClose={onClose} source={source()} />);
    fireEvent.change(nameInput(), { target: { value: "sales-staging" } });
    expect(cloneButton()).toHaveTextContent("Clone as sales-staging");
    fireEvent.click(cloneButton());
    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/apps/clone-id"));
    expect(onClose).toHaveBeenCalled();
    expect(createApp).not.toHaveBeenCalled();
    const [id, body] = cloneApp.mock.calls[0];
    expect(id).toBe("src-id");
    expect(body).toMatchObject({ slug: "sales-staging", branch: "dev", tags: ["ml"], storage_size: "1Gi" });
    // left out (undefined, dropped from the JSON): the source's
    expect(body.secrets_toml).toBeUndefined();
    expect(body).not.toHaveProperty("git_credential_id");
  });

  it("opts out of the secrets, the volume and the credential with explicit nulls", async () => {
    me = makeMe({ storage_enabled: true });
    render(<CreateAppDialog open onClose={vi.fn()} source={source()} />);
    fireEvent.change(nameInput(), { target: { value: "copy" } });
    fireEvent.click(screen.getByLabelText(/copy the secrets of sales/i));
    fireEvent.change(screen.getByLabelText(/persistent storage/i), { target: { value: "" } });
    pickAccess(/none — public repository/i);
    fireEvent.click(cloneButton());
    await vi.waitFor(() => expect(cloneApp).toHaveBeenCalled());
    expect(cloneApp.mock.calls[0][1]).toMatchObject({
      secrets_toml: null,
      storage_size: null,
      git_credential_id: null,
    });
  });

  it("changes the type: a static clone leaves secrets and storage out", async () => {
    me = makeMe({ storage_enabled: true });
    render(<CreateAppDialog open onClose={vi.fn()} source={source()} />);
    fireEvent.change(nameInput(), { target: { value: "site" } });
    fireEvent.click(typeCard("Static site"));
    expect(screen.getByText(/a static site has no secrets/i)).toBeInTheDocument();
    fireEvent.click(cloneButton());
    await vi.waitFor(() => expect(cloneApp).toHaveBeenCalled());
    const body = cloneApp.mock.calls[0][1];
    expect(body).toMatchObject({
      app_type: "static",
      build_command: null,
      secrets_toml: null,
      storage_size: null,
    });
    expect(body).not.toHaveProperty("main_file");
  });
});
