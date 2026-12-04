import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import SettingsTab from "./SettingsTab";
import { makeApp, makeCredential, makeMe } from "@/test-utils/fixtures";
import { addChip, removeChip } from "@/test-utils/pickers";
import type { GitCredentialOut, Me } from "@/lib/types";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const patchApp = vi.fn();
const deleteApp = vi.fn();
const createGitCredential = vi.fn();
const deleteGitCredential = vi.fn();
const rotateWebhookSecret = vi.fn();
const deleteWebhookSecret = vi.fn();
let me: Me | undefined;
let credentials: GitCredentialOut[] = [];
vi.mock("@/lib/api", () => ({
  useMe: () => ({ data: me }),
  useTags: () => ({ data: { tags: ["prod", "beta"] }, isLoading: false }),
  useGitCredentials: () => ({ data: credentials }),
  patchApp: (...a: unknown[]) => patchApp(...a),
  deleteApp: (...a: unknown[]) => deleteApp(...a),
  createGitCredential: (...a: unknown[]) => createGitCredential(...a),
  deleteGitCredential: (...a: unknown[]) => deleteGitCredential(...a),
  rotateWebhookSecret: (...a: unknown[]) => rotateWebhookSecret(...a),
  deleteWebhookSecret: (...a: unknown[]) => deleteWebhookSecret(...a),
}));

// Save buttons in render order: tags, source, repository access, polling, hibernation
const saveButton = (i: number) => screen.getAllByRole("button", { name: /^save$/i })[i];
const switches = () => screen.getAllByRole("switch");

beforeEach(() => {
  patchApp.mockReset().mockResolvedValue({});
  deleteApp.mockReset().mockResolvedValue({});
  createGitCredential.mockReset().mockResolvedValue(makeCredential({ id: "new-cred", scope: "app" }));
  deleteGitCredential.mockReset().mockResolvedValue({});
  rotateWebhookSecret.mockReset().mockResolvedValue({ secret: "s3cret-value" });
  deleteWebhookSecret.mockReset().mockResolvedValue({});
  push.mockReset();
  me = makeMe();
  credentials = [];
});

describe("SettingsTab source", () => {
  it("saves streamlit source fields and reports success", async () => {
    const onSaved = vi.fn();
    render(<SettingsTab app={makeApp()} onSaved={onSaved} />);
    expect(saveButton(1)).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Branch"), { target: { value: "dev" } });
    fireEvent.change(screen.getByLabelText("Main file"), { target: { value: "main.py" } });
    expect(screen.getByText(/saving triggers a rebuild/i)).toBeInTheDocument();
    fireEvent.click(saveButton(1));

    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("settings saved — rebuild scheduled"));
    expect(patchApp).toHaveBeenCalledWith("a1", {
      branch: "dev",
      main_file: "main.py",
      python_version: "3.12",
    });
  });

  it("saves static source fields, omitting an empty build command", async () => {
    render(
      <SettingsTab app={makeApp({ app_type: "static", main_file: null, python_version: null })} onSaved={vi.fn()} />,
    );
    expect(screen.queryByLabelText("Main file")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Output directory"), { target: { value: "build" } });
    fireEvent.click(saveButton(1));
    await vi.waitFor(() =>
      expect(patchApp).toHaveBeenCalledWith("a1", {
        branch: "main",
        build_command: undefined,
        output_dir: "build",
      }),
    );

    fireEvent.change(screen.getByLabelText("Build command (optional)"), { target: { value: "npm run build" } });
    fireEvent.click(saveButton(1));
    await vi.waitFor(() =>
      expect(patchApp).toHaveBeenLastCalledWith("a1", {
        branch: "main",
        build_command: "npm run build",
        output_dir: "build",
      }),
    );
  });

  it("saves a python app's command (a rebuild) or health path (a restart)", async () => {
    const onSaved = vi.fn();
    const app = makeApp({
      app_type: "python",
      main_file: null,
      start_command: "uvicorn main:app --host 0.0.0.0 --port $PORT",
      health_path: "/",
    });
    render(<SettingsTab app={app} onSaved={onSaved} />);
    expect(screen.queryByLabelText("Main file")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/health check path/i), { target: { value: "/healthz" } });
    expect(screen.getByText("saving restarts the app")).toBeInTheDocument();
    fireEvent.click(saveButton(1));
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("settings saved — restart scheduled"));
    expect(patchApp).toHaveBeenCalledWith("a1", {
      branch: "main",
      python_version: "3.12",
      start_command: "uvicorn main:app --host 0.0.0.0 --port $PORT",
      health_path: "/healthz",
    });

    fireEvent.change(screen.getByLabelText(/start command/i), { target: { value: "gradio app.py" } });
    expect(screen.getByText(/saving triggers a rebuild/i)).toBeInTheDocument();
    fireEvent.click(saveButton(1));
    await vi.waitFor(() => expect(onSaved).toHaveBeenLastCalledWith("settings saved — rebuild scheduled"));

    fireEvent.change(screen.getByLabelText(/start command/i), { target: { value: "" } });
    expect(saveButton(1)).toBeDisabled();
  });

  it("shows the error when saving fails", async () => {
    patchApp.mockRejectedValue(new Error("branch not found"));
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Branch"), { target: { value: "nope" } });
    fireEvent.click(saveButton(1));
    expect(await screen.findByText("branch not found")).toBeInTheDocument();
  });

  it("shows the full webhook URL", () => {
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    expect(screen.getByText(`${window.location.origin}/webhooks/a1/token`)).toBeInTheDocument();
  });
});

describe("SettingsTab webhook secret", () => {
  it("generates a secret and shows it once", async () => {
    const onSaved = vi.fn();
    render(<SettingsTab app={makeApp()} onSaved={onSaved} />);
    expect(screen.queryByRole("button", { name: "Remove secret" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Generate secret" }));
    expect(await screen.findByText("s3cret-value")).toBeInTheDocument();
    expect(screen.getByText(/won.t be shown again/)).toBeInTheDocument();
    expect(rotateWebhookSecret).toHaveBeenCalledWith("a1");
    expect(onSaved).toHaveBeenCalledWith("webhook secret generated");
  });

  it("rotates and removes an existing secret, after confirmation", async () => {
    const onSaved = vi.fn();
    render(<SettingsTab app={makeApp({ webhook_secret_set: true })} onSaved={onSaved} />);
    expect(screen.getByText(/unsigned ones are refused/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Rotate secret" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Remove secret" }));
    const dialog = await screen.findByRole("dialog");
    expect(deleteWebhookSecret).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove" }));
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("webhook secret removed"));
    expect(deleteWebhookSecret).toHaveBeenCalledWith("a1");
  });

  it("shows the error when generating fails", async () => {
    rotateWebhookSecret.mockRejectedValue(new Error("app is being deleted"));
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Generate secret" }));
    expect(await screen.findByText("app is being deleted")).toBeInTheDocument();
  });
});

describe("SettingsTab tags", () => {
  it("adds a tag and saves", async () => {
    const onSaved = vi.fn();
    render(<SettingsTab app={makeApp()} onSaved={onSaved} />);
    expect(saveButton(0)).toBeDisabled();

    addChip("Tags", "internal");
    fireEvent.click(saveButton(0));

    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("tags saved"));
    expect(patchApp).toHaveBeenCalledWith("a1", { tags: ["internal"] });
  });

  it("shows the error when saving tags fails", async () => {
    patchApp.mockRejectedValue("forbidden");
    render(<SettingsTab app={makeApp({ tags: ["prod"] })} onSaved={vi.fn()} />);
    removeChip("prod");
    fireEvent.click(saveButton(0));
    expect(await screen.findByText("forbidden")).toBeInTheDocument();
  });
});

describe("SettingsTab polling", () => {
  it("shows platform hints, rejects intervals below the minimum and saves a valid one", async () => {
    const onSaved = vi.fn();
    render(<SettingsTab app={makeApp()} onSaved={onSaved} />);
    fireEvent.click(switches()[0]);

    const field = screen.getByLabelText("Check interval (minutes)");
    expect(field).toHaveAttribute("placeholder", "10");
    expect(screen.getByText("platform default: 10 min · minimum: 5 min")).toBeInTheDocument();

    fireEvent.change(field, { target: { value: "2" } });
    expect(screen.getByText("must be at least 5 min (platform minimum)")).toBeInTheDocument();
    expect(saveButton(3)).toBeDisabled();

    fireEvent.change(field, { target: { value: "15" } });
    fireEvent.click(saveButton(3));
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("auto-update settings saved"));
    expect(patchApp).toHaveBeenCalledWith("a1", { poll_enabled: true, poll_interval_seconds: 900 });
  });

  it("disables polling without an interval and surfaces errors", async () => {
    patchApp.mockRejectedValue(new Error("poll failed"));
    render(<SettingsTab app={makeApp({ poll_enabled: true, poll_interval_seconds: 600 })} onSaved={vi.fn()} />);
    expect(screen.getByLabelText("Check interval (minutes)")).toHaveValue(10);
    fireEvent.click(switches()[0]);
    fireEvent.click(saveButton(3));
    expect(await screen.findByText("poll failed")).toBeInTheDocument();
    expect(patchApp).toHaveBeenCalledWith("a1", { poll_enabled: false, poll_interval_seconds: 600 });
  });
});

describe("SettingsTab hibernation", () => {
  it("rejects timeouts above the maximum and saves a valid one", async () => {
    const onSaved = vi.fn();
    render(<SettingsTab app={makeApp()} onSaved={onSaved} />);
    fireEvent.click(switches()[1]);

    const field = screen.getByLabelText("Idle timeout (hours)");
    expect(field).toHaveAttribute("placeholder", "2");
    expect(screen.getByText("platform default: 2h · maximum: 24h")).toBeInTheDocument();

    fireEvent.change(field, { target: { value: "48" } });
    expect(screen.getByText("must be at most 24h (platform maximum)")).toBeInTheDocument();
    expect(saveButton(4)).toBeDisabled();

    fireEvent.change(field, { target: { value: "1.5" } });
    fireEvent.click(saveButton(4));
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("hibernation settings saved"));
    expect(patchApp).toHaveBeenCalledWith("a1", { hibernate_enabled: true, hibernate_after_seconds: 5400 });
  });

  it("surfaces hibernation save errors", async () => {
    patchApp.mockRejectedValue(new Error("hibernate failed"));
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    fireEvent.click(switches()[1]);
    fireEvent.click(saveButton(4));
    expect(await screen.findByText("hibernate failed")).toBeInTheDocument();
    expect(patchApp).toHaveBeenCalledWith("a1", { hibernate_enabled: true });
  });

  it("falls back to generic hints before the platform limits are known", () => {
    me = undefined;
    render(<SettingsTab app={makeApp({ hibernate_enabled: true, poll_enabled: true })} onSaved={vi.fn()} />);
    expect(screen.getByLabelText("Idle timeout (hours)")).toHaveAttribute("placeholder", "platform default");
    expect(screen.getAllByText("leave blank to use the platform default")).toHaveLength(2);
  });
});

describe("SettingsTab persistent storage", () => {
  const card = () => screen.getByText("Persistent storage").closest(".MuiCard-root") as HTMLElement;

  it("isn't shown where the platform offers no storage, nor for static sites", () => {
    const { rerender } = render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    expect(screen.queryByText("Persistent storage")).not.toBeInTheDocument();
    me = makeMe({ storage_enabled: true });
    rerender(
      <SettingsTab app={makeApp({ app_type: "static", main_file: null, python_version: null })} onSaved={vi.fn()} />,
    );
    expect(screen.queryByText("Persistent storage")).not.toBeInTheDocument();
  });

  it("adds a volume, which restarts the app", async () => {
    me = makeMe({ storage_enabled: true, storage_max_size: "20Gi" });
    patchApp.mockResolvedValue(makeApp({ storage_size: "1Gi", restart_pending: true }));
    const onSaved = vi.fn();
    render(<SettingsTab app={makeApp()} onSaved={onSaved} />);
    const add = within(card()).getByRole("button", { name: /add storage/i });
    expect(add).toBeDisabled();
    expect(within(card()).getByText(/maximum: 20Gi/)).toBeInTheDocument();

    fireEvent.change(within(card()).getByLabelText(/size/i), { target: { value: "1Gi" } });
    expect(within(card()).getByText(/a few seconds of downtime/)).toBeInTheDocument();
    fireEvent.click(add);

    await vi.waitFor(() =>
      expect(onSaved).toHaveBeenCalledWith("persistent storage added — the app restarts on it"),
    );
    expect(patchApp).toHaveBeenCalledWith("a1", { storage_size: "1Gi" });
  });

  it("grows the volume, never shrinks it", async () => {
    me = makeMe({ storage_enabled: true });
    patchApp.mockResolvedValue(makeApp({ state: "sleeping", storage_size: "2Gi" }));
    const onSaved = vi.fn();
    render(<SettingsTab app={makeApp({ storage_size: "1Gi" })} onSaved={onSaved} />);
    expect(within(card()).getByText("1Gi")).toBeInTheDocument();
    const size = within(card()).getByLabelText(/size/i);
    const grow = within(card()).getByRole("button", { name: /grow/i });
    expect(size).toHaveValue("1Gi");
    expect(grow).toBeDisabled();

    fireEvent.change(size, { target: { value: "512Mi" } });
    expect(within(card()).getByText("can only grow (the volume has 1Gi)")).toBeInTheDocument();
    expect(grow).toBeDisabled();
    fireEvent.change(size, { target: { value: "1024Mi" } });
    expect(grow).toBeDisabled(); // the same size

    fireEvent.change(size, { target: { value: "2Gi" } });
    fireEvent.click(grow);
    await vi.waitFor(() =>
      expect(onSaved).toHaveBeenCalledWith("volume grown — the app gets it when it next starts"),
    );
  });

  it("shows the API's refusal", async () => {
    me = makeMe({ storage_enabled: true });
    patchApp.mockRejectedValue(new Error("storage_size must be at most 10Gi (platform maximum)"));
    render(<SettingsTab app={makeApp({ storage_size: "1Gi" })} onSaved={vi.fn()} />);
    fireEvent.change(within(card()).getByLabelText(/size/i), { target: { value: "2Gi" } });
    fireEvent.click(within(card()).getByRole("button", { name: /grow/i }));
    expect(await within(card()).findByText(/platform maximum/)).toBeInTheDocument();
  });

  it("describes an existing volume once the platform stops offering storage", () => {
    render(<SettingsTab app={makeApp({ storage_size: "1Gi" })} onSaved={vi.fn()} />);
    expect(within(card()).getByText(/so the volume can't grow/)).toBeInTheDocument();
    expect(within(card()).queryByRole("button", { name: /grow/i })).not.toBeInTheDocument();
  });
});

describe("SettingsTab danger zone", () => {
  it("says the volume and its data go with the app", async () => {
    render(<SettingsTab app={makeApp({ storage_size: "3Gi" })} onSaved={vi.fn()} />);
    expect(screen.getByText(/and its persistent volume with all its data/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /delete this app/i }));
    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).getByText(
        'This also deletes its 3Gi volume and all the data on it. Type the app slug ("my-app") to confirm deletion.',
      ),
    ).toBeInTheDocument();
  });

  it("deletes the app after typing its slug, then goes home", async () => {
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /delete this app/i }));

    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: /delete forever/i });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByPlaceholderText("my-app"), { target: { value: "my-app" } });
    fireEvent.click(confirm);

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/"));
    expect(deleteApp).toHaveBeenCalledWith("a1");
  });

  it("cancelling the dialog doesn't delete", async () => {
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /delete this app/i }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: /cancel/i }));
    expect(deleteApp).not.toHaveBeenCalled();
  });
});

describe("SettingsTab repository access", () => {
  const privateApp = (overrides = {}) =>
    makeApp({ repo_url: "https://github.com/org/private", slug: "private", ...overrides });
  const access = () => screen.getByRole("combobox", { name: /repository access/i });
  const pick = (label: RegExp | string) => {
    fireEvent.mouseDown(access());
    fireEvent.click(within(screen.getByRole("listbox")).getByText(label));
  };

  it("attaches a credential and says the next build uses it", async () => {
    credentials = [makeCredential({ id: "c1" })];
    patchApp.mockResolvedValue(privateApp({ git_credential_id: "c1" }));
    const onSaved = vi.fn();
    render(<SettingsTab app={privateApp()} onSaved={onSaved} />);
    expect(saveButton(2)).toBeDisabled();
    pick(/^team-github/);
    fireEvent.click(saveButton(2));
    await vi.waitFor(() =>
      expect(onSaved).toHaveBeenCalledWith("repository access saved — redeploy to build with it"),
    );
    expect(patchApp).toHaveBeenCalledWith("a1", { git_credential_id: "c1" });
  });

  it("detaches it with an explicit null", async () => {
    credentials = [makeCredential({ id: "c1" })];
    patchApp.mockResolvedValue(privateApp());
    render(<SettingsTab app={privateApp({ git_credential_id: "c1" })} onSaved={vi.fn()} />);
    expect(access()).toHaveTextContent("team-github");
    pick("None — public repository");
    fireEvent.click(saveButton(2));
    await vi.waitFor(() => expect(patchApp).toHaveBeenCalledWith("a1", { git_credential_id: null }));
  });

  it("keeps this app's own credential selectable, not another app's", () => {
    credentials = [
      makeCredential({ id: "mine", name: "private", scope: "app", apps: ["private"] }),
      makeCredential({ id: "theirs", name: "other", scope: "app", apps: ["other"] }),
    ];
    render(<SettingsTab app={privateApp({ git_credential_id: "mine" })} onSaved={vi.fn()} />);
    fireEvent.mouseDown(access());
    const options = within(screen.getByRole("listbox"));
    expect(options.getByText(/^private — HTTPS token · this app's/)).toBeInTheDocument();
    expect(options.queryByText(/^other/)).not.toBeInTheDocument();
  });

  it("replaces it with a new token, named not to clash", async () => {
    credentials = [makeCredential({ id: "mine", name: "private", scope: "app", apps: ["private"] })];
    patchApp.mockResolvedValue(privateApp({ git_credential_id: "new-cred" }));
    render(<SettingsTab app={privateApp({ git_credential_id: "mine" })} onSaved={vi.fn()} />);
    pick("New credential…");
    expect(screen.getByLabelText("Credential name")).toHaveValue("private-2");
    fireEvent.change(screen.getByLabelText("Token"), { target: { value: "ghp_rotated" } });
    fireEvent.change(screen.getByLabelText(/username/i), { target: { value: "oauth2" } });
    fireEvent.click(saveButton(2));
    await vi.waitFor(() => expect(patchApp).toHaveBeenCalledWith("a1", { git_credential_id: "new-cred" }));
    expect(createGitCredential).toHaveBeenCalledWith({
      name: "private-2",
      kind: "https_token",
      host: "github.com",
      scope: "app",
      token: "ghp_rotated",
      username: "oauth2",
    });
  });

  it("shows a failed access test and drops the credential it created", async () => {
    patchApp.mockRejectedValue(new Error("repository access test with git credential 'private' failed"));
    render(<SettingsTab app={privateApp()} onSaved={vi.fn()} />);
    pick("New credential…");
    fireEvent.change(screen.getByLabelText("Token"), { target: { value: "ghp_wrong" } });
    fireEvent.click(saveButton(2));
    expect(await screen.findByText(/access test .* failed/)).toBeInTheDocument();
    expect(deleteGitCredential).toHaveBeenCalledWith("new-cred");
  });
});

describe("SettingsTab repository (issue #384)", () => {
  const repo = () => screen.getByLabelText("Repository");
  const access = () => screen.getByRole("combobox", { name: /repository access/i });
  const pick = (label: RegExp | string) => {
    fireEvent.mouseDown(access());
    fireEvent.click(within(screen.getByRole("listbox")).getByText(label));
  };

  it("saves another repository with the source, a rebuild, and says what it means", async () => {
    const onSaved = vi.fn();
    patchApp.mockResolvedValue(makeApp({ repo_url: "https://gitlab.com/org/moved" }));
    render(<SettingsTab app={makeApp()} onSaved={onSaved} />);
    expect(repo()).toHaveValue("https://example.com/repo.git");
    fireEvent.change(repo(), { target: { value: " https://gitlab.com/org/moved " } });
    expect(screen.getByText(/earlier builds can no longer be redeployed/)).toBeInTheDocument();
    expect(screen.getByText(/saving triggers a rebuild/i)).toBeInTheDocument();
    expect(screen.getByText("saved with the new repository (Source, above)")).toBeInTheDocument();
    expect(saveButton(2)).toBeDisabled(); // repository access: saved with it
    fireEvent.click(saveButton(1));
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("settings saved — rebuild scheduled"));
    // no credential before or after: none sent
    expect(patchApp).toHaveBeenCalledWith("a1", {
      branch: "main",
      main_file: "app.py",
      python_version: "3.12",
      repo_url: "https://gitlab.com/org/moved",
    });
  });

  it("refuses what isn't a repository URL", () => {
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    fireEvent.change(repo(), { target: { value: "not a url" } });
    expect(screen.getByText(/a remote git URL/)).toBeInTheDocument();
    expect(saveButton(1)).toBeDisabled();
  });

  it("offers the new host's credentials, and sends the one chosen with the URL", async () => {
    credentials = [
      makeCredential({ id: "gh" }),
      makeCredential({ id: "gl", name: "team-gitlab", host: "gitlab.com" }),
    ];
    patchApp.mockResolvedValue(makeApp({ git_credential_id: "gl" }));
    render(<SettingsTab app={makeApp({ repo_url: "https://github.com/org/x", git_credential_id: "gh" })}
      onSaved={vi.fn()} />);
    fireEvent.change(repo(), { target: { value: "https://gitlab.com/org/x" } });
    fireEvent.mouseDown(access());
    const options = within(screen.getByRole("listbox"));
    expect(options.getByText(/^team-gitlab/)).toBeInTheDocument();
    expect(options.getByText(/^team-github/)).toBeInTheDocument(); // the current one stays listed
    fireEvent.click(options.getByText(/^team-gitlab/));
    fireEvent.click(saveButton(1));
    await vi.waitFor(() =>
      expect(patchApp).toHaveBeenCalledWith("a1", expect.objectContaining({
        repo_url: "https://gitlab.com/org/x",
        git_credential_id: "gl",
      })),
    );
  });

  it("detaches the credential with the new URL, or keeps it for the server to check", async () => {
    credentials = [makeCredential({ id: "gh" })];
    const app = makeApp({ repo_url: "https://github.com/org/x", git_credential_id: "gh" });
    const { unmount } = render(<SettingsTab app={app} onSaved={vi.fn()} />);
    fireEvent.change(repo(), { target: { value: "https://github.com/org/moved" } });
    fireEvent.click(saveButton(1));
    await vi.waitFor(() => expect(patchApp).toHaveBeenCalled());
    expect(patchApp.mock.calls[0][1]).not.toHaveProperty("git_credential_id");
    unmount();

    patchApp.mockReset().mockResolvedValue(makeApp());
    render(<SettingsTab app={app} onSaved={vi.fn()} />);
    fireEvent.change(repo(), { target: { value: "https://gitlab.com/org/public" } });
    pick("None — public repository");
    fireEvent.click(saveButton(1));
    await vi.waitFor(() =>
      expect(patchApp).toHaveBeenCalledWith("a1", expect.objectContaining({ git_credential_id: null })),
    );
  });

  it("shows the server's refusal of a credential that doesn't fit", async () => {
    patchApp.mockRejectedValue(new Error("git credential 'team-github' doesn't fit the new repository"));
    render(<SettingsTab app={makeApp({ git_credential_id: "c1" })} onSaved={vi.fn()} />);
    fireEvent.change(repo(), { target: { value: "git@github.com:org/x.git" } });
    fireEvent.click(saveButton(1));
    expect(await screen.findByText(/doesn't fit the new repository/)).toBeInTheDocument();
  });
});
