import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import CreateAppDialog from "./CreateAppDialog";
import { makeApp, makeCredential, makeMe } from "@/test-utils/fixtures";
import { addChip } from "@/test-utils/pickers";
import type { GitCredentialOut, Me } from "@/lib/types";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const createApp = vi.fn();
const cloneApp = vi.fn();
const createGitCredential = vi.fn();
const deleteGitCredential = vi.fn();
let me: Me | undefined;
let credentials: GitCredentialOut[] = [];
vi.mock("@/lib/api", () => ({
  useMe: () => ({ data: me }),
  useTags: () => ({ data: { tags: [] } }),
  useGroups: () => ({ data: { groups: ["team"] } }),
  useGitCredentials: () => ({ data: credentials }),
  createApp: (...a: unknown[]) => createApp(...a),
  cloneApp: (...a: unknown[]) => cloneApp(...a),
  createGitCredential: (...a: unknown[]) => createGitCredential(...a),
  deleteGitCredential: (...a: unknown[]) => deleteGitCredential(...a),
}));

const deploy = () => screen.getByRole("button", { name: /^deploy$/i });

function fillRequired(slug = "new-app") {
  fireEvent.change(screen.getByLabelText(/^slug/i), { target: { value: slug } });
  fireEvent.change(screen.getByLabelText(/git repository url/i), {
    target: { value: "  https://github.com/org/repo  " },
  });
}

beforeEach(() => {
  createApp.mockReset().mockResolvedValue(makeApp({ id: "new-id" }));
  cloneApp.mockReset().mockResolvedValue(makeApp({ id: "clone-id" }));
  createGitCredential.mockReset().mockResolvedValue(makeCredential({ id: "new-cred", scope: "app" }));
  deleteGitCredential.mockReset().mockResolvedValue({ status: "deleted" });
  push.mockReset();
  me = makeMe();
  credentials = [];
});

const access = () => screen.getByRole("combobox", { name: /repository access/i });

function pickAccess(label: RegExp | string) {
  fireEvent.mouseDown(access());
  fireEvent.click(within(screen.getByRole("listbox")).getByText(label));
}

describe("CreateAppDialog", () => {
  it("validates the slug before enabling Deploy", () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    expect(deploy()).toBeDisabled();

    fireEvent.change(screen.getByLabelText(/^slug/i), { target: { value: "Bad_Slug" } });
    expect(screen.getByLabelText(/^slug/i)).toHaveValue("bad_slug");
    expect(screen.getByText(/lowercase letters, digits and dashes only/)).toBeInTheDocument();

    fillRequired();
    expect(deploy()).toBeEnabled();
  });

  it("creates a public streamlit app with secrets and opens it", async () => {
    const onClose = vi.fn();
    render(<CreateAppDialog open onClose={onClose} />);
    fillRequired();
    fireEvent.change(screen.getByLabelText("Branch"), { target: { value: "  " } });
    fireEvent.click(screen.getByText("Secrets (optional)"));
    fireEvent.change(screen.getByPlaceholderText(/api_key/), { target: { value: 'k = "v"\n' } });
    addChip("Tags", "demo");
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

  it("offers persistent storage only where the platform does, for Streamlit apps", () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    expect(screen.queryByLabelText(/persistent storage/i)).not.toBeInTheDocument();
  });

  it("creates a streamlit app with a volume, within the platform maximum", async () => {
    me = makeMe({ storage_enabled: true, storage_max_size: "5Gi" });
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired();
    const storage = screen.getByLabelText(/persistent storage/i);
    expect(screen.getByText(/up to 5Gi/)).toBeInTheDocument();

    fireEvent.change(storage, { target: { value: "8Gi" } });
    expect(screen.getByText("at most 5Gi (platform maximum)")).toBeInTheDocument();
    expect(deploy()).toBeDisabled();
    fireEvent.change(storage, { target: { value: "1.5Gi" } });
    expect(screen.getByText(/a whole size in Mi, Gi or Ti/)).toBeInTheDocument();
    expect(deploy()).toBeDisabled();

    fireEvent.change(storage, { target: { value: " 2Gi " } });
    expect(deploy()).toBeEnabled();
    fireEvent.click(deploy());
    await vi.waitFor(() => expect(createApp).toHaveBeenCalled());
    expect(createApp.mock.calls[0][0]).toMatchObject({ app_type: "streamlit", storage_size: "2Gi" });
  });

  it("doesn't send storage for a static site", async () => {
    me = makeMe({ storage_enabled: true });
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired("site");
    fireEvent.change(screen.getByLabelText(/persistent storage/i), { target: { value: "1Gi" } });
    fireEvent.mouseDown(screen.getByRole("combobox", { name: /app type/i }));
    fireEvent.click(within(screen.getByRole("listbox")).getByText("Static site"));
    expect(screen.queryByLabelText(/persistent storage/i)).not.toBeInTheDocument();
    fireEvent.click(deploy());
    await vi.waitFor(() => expect(createApp).toHaveBeenCalled());
    expect(createApp.mock.calls[0][0].storage_size).toBeUndefined();
  });

  it("creates a private static site restricted to groups", async () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired("site");

    fireEvent.mouseDown(screen.getByRole("combobox", { name: /app type/i }));
    fireEvent.click(within(screen.getByRole("listbox")).getByText("Static site"));
    expect(screen.queryByText("Secrets (optional)")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Output directory"), { target: { value: " " } });

    fireEvent.click(screen.getByRole("switch"));
    addChip("Allowed groups", "team");
    fireEvent.click(deploy());

    await vi.waitFor(() => expect(createApp).toHaveBeenCalled());
    expect(createApp.mock.calls[0][0]).toMatchObject({
      slug: "site",
      app_type: "static",
      build_command: undefined,
      output_dir: ".",
      public: false,
      allowed_groups: ["team"],
      secrets_toml: undefined,
    });
  });

  it("creates a python web app from a framework template", async () => {
    render(<CreateAppDialog open onClose={vi.fn()} />);
    fillRequired("api");
    fireEvent.mouseDown(screen.getByRole("combobox", { name: /app type/i }));
    fireEvent.click(within(screen.getByRole("listbox")).getByText("Python web app"));
    expect(screen.queryByLabelText("Main file")).not.toBeInTheDocument();
    // Gradio first, its command filled in
    expect(screen.getByLabelText(/start command/i)).toHaveValue(
      "env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT python app.py",
    );
    fireEvent.mouseDown(screen.getByRole("combobox", { name: /framework/i }));
    fireEvent.click(within(screen.getByRole("listbox")).getByText("FastAPI"));
    expect(screen.getByText("main.py defines app = FastAPI()")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Secrets (optional)"));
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
    fireEvent.mouseDown(screen.getByRole("combobox", { name: /app type/i }));
    fireEvent.click(within(screen.getByRole("listbox")).getByText("Python web app"));
    const command = screen.getByLabelText(/start command/i);
    fireEvent.change(command, { target: { value: "  " } });
    expect(screen.getByText("a start command is required")).toBeInTheDocument();
    expect(deploy()).toBeDisabled();
    fireEvent.change(command, { target: { value: "--port 1" } });
    expect(screen.getByText(/not an option/)).toBeInTheDocument();
    fireEvent.change(command, { target: { value: "python serve.py" } });
    expect(screen.getByRole("combobox", { name: /framework/i })).toHaveTextContent("Other (custom command)");
    fireEvent.change(screen.getByLabelText(/health check path/i), { target: { value: "healthz" } });
    expect(screen.getByText(/a URL path starting with/)).toBeInTheDocument();
    expect(deploy()).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/health check path/i), { target: { value: "/healthz" } });
    expect(deploy()).toBeEnabled();
  });

  it("forces private apps when the platform restricts publishing", async () => {
    me = makeMe({ can_publish: false });
    render(<CreateAppDialog open onClose={vi.fn()} />);
    expect(screen.getByRole("switch")).toBeDisabled();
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
    fireEvent.change(screen.getByLabelText(/^slug/i), { target: { value: "ssh-app" } });
    fireEvent.change(screen.getByLabelText(/git repository url/i), {
      target: { value: "git@github.com:org/repo.git" },
    });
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
    fireEvent.change(screen.getByLabelText(/git repository url/i), {
      target: { value: "http://git.internal/org/repo" },
    });
    expect(screen.getByText(/never sent in clear text/)).toBeInTheDocument();
    fireEvent.mouseDown(access());
    expect(within(screen.getByRole("listbox")).getByText("New credential…")).toHaveAttribute(
      "aria-disabled",
      "true",
    );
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
    });
  const cloneButton = () => screen.getByRole("button", { name: /^clone$/i });

  it("starts from the source's settings, with an empty slug", () => {
    me = makeMe({ storage_enabled: true });
    render(<CreateAppDialog open onClose={vi.fn()} source={source()} />);
    expect(screen.getByText("Clone sales")).toBeInTheDocument();
    expect(screen.getByLabelText(/^slug/i)).toHaveValue("");
    expect(screen.getByLabelText(/git repository url/i)).toHaveValue("https://github.com/org/sales");
    expect(screen.getByLabelText("Branch")).toHaveValue("dev");
    expect(screen.getByLabelText("Main file")).toHaveValue("app/main.py");
    expect(screen.getByLabelText(/persistent storage/i)).toHaveValue("1Gi");
    expect(access()).toHaveTextContent(/sales-gh — as sales/);
    expect(screen.getByLabelText(/copy the secrets of sales/i)).toBeChecked();
    expect(screen.queryByText("Secrets (optional)")).not.toBeInTheDocument();
    expect(cloneButton()).toBeDisabled();
  });

  it("clones with the source's secrets and credential", async () => {
    me = makeMe({ storage_enabled: true });
    const onClose = vi.fn();
    render(<CreateAppDialog open onClose={onClose} source={source()} />);
    fireEvent.change(screen.getByLabelText(/^slug/i), { target: { value: "sales-staging" } });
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
    fireEvent.change(screen.getByLabelText(/^slug/i), { target: { value: "copy" } });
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
    fireEvent.change(screen.getByLabelText(/^slug/i), { target: { value: "site" } });
    fireEvent.mouseDown(screen.getByRole("combobox", { name: /app type/i }));
    fireEvent.click(within(screen.getByRole("listbox")).getByText("Static site"));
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
