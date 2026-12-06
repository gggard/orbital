import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import SettingsTab from "./SettingsTab";
import { makeApp, makeCredential, makeMe } from "@/test-utils/fixtures";
import { removeChip } from "@/test-utils/pickers";
import type { AppOut, GitCredentialOut, Me } from "@/lib/types";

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

const bar = () => screen.getByRole("region", { name: "Unsaved changes" });
const queryBar = () => screen.queryByRole("region", { name: "Unsaved changes" });
const saveButton = () => within(bar()).getByRole("button", { name: /^save( and rebuild)?$/i });
const section = (name: string) => screen.getByRole("region", { name });
// (the Tags section is labelled "Tags" too: the picker is the combobox)
function addChip(label: string, value: string) {
  const input = screen.getByRole("combobox", { name: label });
  fireEvent.change(input, { target: { value } });
  fireEvent.keyDown(input, { key: "Enter" });
}
const change = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

// the API answers a PATCH with the app as it is then
function answering(base: AppOut) {
  patchApp.mockImplementation(async (_id: string, body: Record<string, unknown>) => ({
    ...base,
    ...(body.branch !== undefined && { branch: body.branch }),
    ...(body.main_file !== undefined && { main_file: body.main_file }),
    ...(body.tags !== undefined && { tags: body.tags }),
    ...(body.poll_enabled !== undefined && { poll_enabled: body.poll_enabled }),
    ...(body.poll_interval_seconds !== undefined && { poll_interval_seconds: body.poll_interval_seconds }),
  }));
}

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

describe("SettingsTab layout", () => {
  it("has the sections, a nav to them, and no bar until something changes", () => {
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    for (const name of ["Source", "Automatic deploys", "Runtime & storage", "Tags", "Danger zone"])
      expect(section(name)).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Settings sections" });
    expect(within(nav).getAllByRole("link").map((l) => l.textContent)).toEqual([
      "Source",
      "Automatic deploys",
      "Runtime & storage",
      "Tags",
      "Danger zone",
    ]);
    expect(within(nav).getByRole("link", { name: "Source" })).toHaveAttribute("aria-current", "location");
    expect(queryBar()).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^save$/i })).not.toBeInTheDocument();
  });

  it("only shows the fields of the app's type", () => {
    const { rerender } = render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    expect(screen.getByLabelText("Main file")).toBeInTheDocument();
    expect(screen.queryByLabelText(/build command/i)).not.toBeInTheDocument();
    rerender(<SettingsTab app={makeApp({ app_type: "static", main_file: null, python_version: null })} onSaved={vi.fn()} />);
    expect(screen.queryByLabelText("Main file")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Python")).not.toBeInTheDocument();
    expect(screen.getByLabelText(/build command/i)).toBeInTheDocument();
    expect(screen.getByLabelText("Output directory")).toBeInTheDocument();
  });
});

describe("SettingsTab unsaved changes bar", () => {
  it("lists changes by section, says a rebuild comes, and saves them in one PATCH", async () => {
    const app = makeApp();
    answering(app);
    const onSaved = vi.fn();
    render(<SettingsTab app={app} onSaved={onSaved} />);

    change("Main file", "main.py");
    expect(bar()).toHaveTextContent("1 unsaved change · Source › Main file — saving rebuilds the app");
    addChip("Tags", "internal");
    change("Branch", "dev");
    expect(bar()).toHaveTextContent("3 unsaved changes · Source › Branch, Main file · Tags › Tags");
    fireEvent.click(within(bar()).getByRole("button", { name: "Save and rebuild" }));

    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("settings saved — rebuild scheduled"));
    expect(patchApp).toHaveBeenCalledTimes(1);
    expect(patchApp).toHaveBeenCalledWith("a1", { branch: "dev", main_file: "main.py", tags: ["internal"] });
    // the form shows the saved values, with nothing left to save
    await vi.waitFor(() => expect(queryBar()).not.toBeInTheDocument());
    expect(screen.getByLabelText("Branch")).toHaveValue("dev");
  });

  it("says Save, not rebuild, for changes that apply live", async () => {
    const app = makeApp();
    answering(app);
    const onSaved = vi.fn();
    render(<SettingsTab app={app} onSaved={onSaved} />);
    addChip("Tags", "internal");
    expect(bar()).toHaveTextContent("applies at once");
    expect(within(bar()).queryByRole("button", { name: "Save and rebuild" })).not.toBeInTheDocument();
    fireEvent.click(saveButton());
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("settings saved"));
    expect(patchApp).toHaveBeenCalledWith("a1", { tags: ["internal"] });
  });

  it("discards every change", () => {
    render(<SettingsTab app={makeApp({ tags: ["prod"] })} onSaved={vi.fn()} />);
    change("Branch", "dev");
    removeChip("prod");
    fireEvent.click(within(bar()).getByRole("button", { name: "Discard" }));
    expect(screen.getByLabelText("Branch")).toHaveValue("main");
    expect(screen.getByText("prod")).toBeInTheDocument();
    expect(patchApp).not.toHaveBeenCalled();
  });

  it("goes away when a change is undone by hand", async () => {
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    change("Branch", "dev");
    expect(bar()).toBeInTheDocument();
    change("Branch", "main");
    await vi.waitFor(() => expect(queryBar()).not.toBeInTheDocument());
  });

  it("shows the API's refusal next to its field and keeps the bar open", async () => {
    patchApp.mockRejectedValue(new Error("unsupported python version '3.12'"));
    render(<SettingsTab app={makeApp({ python_version: "3.11" })} onSaved={vi.fn()} />);
    fireEvent.mouseDown(screen.getByLabelText("Python"));
    fireEvent.click(within(screen.getByRole("listbox")).getByText("3.12"));
    // the menu closes with a transition: wait it out, or reopening below can
    // find two listboxes when the machine is busy
    await waitFor(() => expect(screen.queryByRole("listbox")).not.toBeInTheDocument());
    fireEvent.click(saveButton());
    expect(
      await screen.findByText("unsupported python version '3.12'", undefined, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(bar()).toHaveTextContent("Not saved: see Python");
    // editing the field again clears its error
    fireEvent.mouseDown(screen.getByLabelText("Python"));
    fireEvent.click(within(screen.getByRole("listbox")).getByText("3.11"));
    expect(screen.queryByText("unsupported python version '3.12'")).not.toBeInTheDocument();
  });

  it("shows a refusal it can't place in the bar", async () => {
    patchApp.mockRejectedValue(new Error("read-only access: your role cannot modify this app"));
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    change("Branch", "nope");
    fireEvent.click(saveButton());
    expect(await within(bar()).findByRole("alert")).toHaveTextContent(
      "Not saved: read-only access: your role cannot modify this app",
    );
  });

  it("can't save while a field is wrong, and says which", () => {
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    change("Repository", "not a url");
    expect(screen.getByText(/a remote git URL/)).toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
    expect(bar()).toHaveTextContent("Fix Repository to save.");
  });
});

describe("SettingsTab source", () => {
  it("saves static source fields, an empty build command clearing it", async () => {
    render(
      <SettingsTab
        app={makeApp({ app_type: "static", main_file: null, python_version: null, build_command: "npm run build" })}
        onSaved={vi.fn()}
      />,
    );
    change("Output directory", "build");
    change(/build command/i, "");
    fireEvent.click(saveButton());
    await vi.waitFor(() => expect(patchApp).toHaveBeenCalledWith("a1", { build_command: "", output_dir: "build" }));
  });

  it("saves a python app's health path (a restart) or command (a rebuild)", async () => {
    const onSaved = vi.fn();
    const app = makeApp({
      app_type: "python",
      main_file: null,
      start_command: "uvicorn main:app --host 0.0.0.0 --port $PORT",
      health_path: "/",
    });
    render(<SettingsTab app={app} onSaved={onSaved} />);
    change(/health check path/i, "/healthz");
    expect(bar()).toHaveTextContent("saving restarts the app");
    fireEvent.click(saveButton());
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("settings saved — restart scheduled"));
    expect(patchApp).toHaveBeenCalledWith("a1", { health_path: "/healthz" });

    change(/start command/i, "gradio app.py");
    expect(within(bar()).getByRole("button", { name: "Save and rebuild" })).toBeEnabled();
    change(/start command/i, "");
    expect(saveButton()).toBeDisabled();
  });

  it("notes what a pinned app does with each change", () => {
    render(<SettingsTab app={makeApp({ pinned_commit: "abcdef1234567890" })} onSaved={vi.fn()} />);
    expect(section("Source")).toHaveTextContent(/Pinned to commit abcdef1234: another branch or repository unpins/);
    expect(section("Automatic deploys")).toHaveTextContent(/so are all pushes while the app is pinned/);
  });
});

describe("SettingsTab repository (issue #384)", () => {
  const access = () => screen.getByRole("combobox", { name: /repository access/i });

  it("saves another repository, a rebuild, and says what it means", async () => {
    const onSaved = vi.fn();
    patchApp.mockResolvedValue(makeApp({ repo_url: "https://gitlab.com/org/moved" }));
    render(<SettingsTab app={makeApp()} onSaved={onSaved} />);
    change("Repository", " https://gitlab.com/org/moved ");
    expect(screen.getByText(/earlier builds can no longer be redeployed/)).toBeInTheDocument();
    expect(bar()).toHaveTextContent("Source › Repository — saving rebuilds the app");
    fireEvent.click(saveButton());
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("settings saved — rebuild scheduled"));
    // the credential didn't change: not sent (the server checks the one kept)
    expect(patchApp).toHaveBeenCalledWith("a1", { repo_url: "https://gitlab.com/org/moved" });
  });

  it("offers the new host's credentials, and sends the one chosen with the URL", async () => {
    credentials = [makeCredential({ id: "gh" }), makeCredential({ id: "gl", name: "team-gitlab", host: "gitlab.com" })];
    render(<SettingsTab app={makeApp({ repo_url: "https://github.com/org/x", git_credential_id: "gh" })} onSaved={vi.fn()} />);
    change("Repository", "https://gitlab.com/org/x");
    fireEvent.mouseDown(access());
    const options = within(screen.getByRole("listbox"));
    expect(options.getByText(/^team-github/)).toBeInTheDocument(); // the current one stays listed
    fireEvent.click(options.getByText(/^team-gitlab/));
    expect(bar()).toHaveTextContent("Source › Repository, Repository access");
    fireEvent.click(saveButton());
    await vi.waitFor(() =>
      expect(patchApp).toHaveBeenCalledWith("a1", { repo_url: "https://gitlab.com/org/x", git_credential_id: "gl" }),
    );
  });

  it("shows the server's refusal of a credential that doesn't fit, by the picker", async () => {
    patchApp.mockRejectedValue(new Error("git credential 'team-github' doesn't fit the new repository"));
    render(<SettingsTab app={makeApp({ git_credential_id: "c1" })} onSaved={vi.fn()} />);
    change("Repository", "git@github.com:org/x.git");
    fireEvent.click(saveButton());
    expect(await within(section("Source")).findByText(/doesn't fit the new repository/)).toBeInTheDocument();
    expect(bar()).toBeInTheDocument();
  });
});

describe("SettingsTab repository access", () => {
  const privateApp = (overrides = {}) => makeApp({ repo_url: "https://github.com/org/private", slug: "private", ...overrides });
  const pick = (label: RegExp | string) => {
    fireEvent.mouseDown(screen.getByRole("combobox", { name: /repository access/i }));
    fireEvent.click(within(screen.getByRole("listbox")).getByText(label));
  };

  it("attaches a credential, live, or detaches it with an explicit null", async () => {
    credentials = [makeCredential({ id: "c1" })];
    const onSaved = vi.fn();
    const { unmount } = render(<SettingsTab app={privateApp()} onSaved={onSaved} />);
    pick(/^team-github/);
    expect(screen.getByText(/access is tested on save; the next build uses it/)).toBeInTheDocument();
    expect(bar()).toHaveTextContent("applies at once");
    fireEvent.click(saveButton());
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("settings saved"));
    expect(patchApp).toHaveBeenCalledWith("a1", { git_credential_id: "c1" });
    unmount();

    render(<SettingsTab app={privateApp({ git_credential_id: "c1" })} onSaved={vi.fn()} />);
    pick("None — public repository");
    fireEvent.click(saveButton());
    await vi.waitFor(() => expect(patchApp).toHaveBeenLastCalledWith("a1", { git_credential_id: null }));
  });

  it("creates a new token first, with the other changes in the same PATCH", async () => {
    credentials = [makeCredential({ id: "mine", name: "private", scope: "app", apps: ["private"] })];
    render(<SettingsTab app={privateApp({ git_credential_id: "mine" })} onSaved={vi.fn()} />);
    pick("New credential…");
    expect(screen.getByLabelText("Credential name")).toHaveValue("private-2");
    expect(saveButton()).toBeDisabled();
    expect(bar()).toHaveTextContent("Complete the new credential");
    fireEvent.change(screen.getByLabelText("Token"), { target: { value: "ghp_rotated" } });
    change("Branch", "dev");
    fireEvent.click(saveButton());
    await vi.waitFor(() =>
      expect(patchApp).toHaveBeenCalledWith("a1", { branch: "dev", git_credential_id: "new-cred" }),
    );
    expect(createGitCredential).toHaveBeenCalledWith(
      expect.objectContaining({ name: "private-2", host: "github.com", scope: "app", token: "ghp_rotated" }),
    );
  });

  it("drops the credential it created when the save fails", async () => {
    patchApp.mockRejectedValue(new Error("repository access test with git credential 'private' failed"));
    render(<SettingsTab app={privateApp()} onSaved={vi.fn()} />);
    pick("New credential…");
    fireEvent.change(screen.getByLabelText("Token"), { target: { value: "ghp_wrong" } });
    fireEvent.click(saveButton());
    expect(await screen.findByText(/access test .* failed/)).toBeInTheDocument();
    expect(deleteGitCredential).toHaveBeenCalledWith("new-cred");
  });
});

describe("SettingsTab automatic deploys", () => {
  it("shows the full webhook URL, with a Copy button", async () => {
    const writeText = vi.fn();
    Object.assign(navigator, { clipboard: { writeText } });
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    const url = `${window.location.origin}/webhooks/a1/token`;
    expect(screen.getByRole("textbox", { name: "Webhook URL" })).toHaveValue(url);
    fireEvent.click(screen.getByRole("button", { name: "Copy the webhook URL" }));
    expect(writeText).toHaveBeenCalledWith(url);
    expect(await screen.findByText("Copied")).toBeInTheDocument();
  });

  it("switches to webhook + polling with an interval, within the platform's limits", async () => {
    const app = makeApp();
    answering(app);
    const onSaved = vi.fn();
    render(<SettingsTab app={app} onSaved={onSaved} />);
    expect(screen.getByRole("radio", { name: /push webhook/i })).toBeChecked();
    expect(screen.queryByLabelText("Check interval (minutes)")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /webhook \+ polling/i }));
    expect(screen.getByText("also checks main every 10 min")).toBeInTheDocument();

    const field = screen.getByLabelText("Check interval (minutes)");
    expect(field).toHaveAttribute("placeholder", "10");
    expect(screen.getByText("platform default: 10 min · minimum: 5 min")).toBeInTheDocument();
    fireEvent.change(field, { target: { value: "2" } });
    expect(screen.getByText("must be at least 5 min (platform minimum)")).toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
    fireEvent.change(field, { target: { value: "15" } });
    expect(screen.getByText("also checks main every 15 min")).toBeInTheDocument();
    expect(bar()).toHaveTextContent("Automatic deploys › Deploy on, Poll interval");
    fireEvent.click(saveButton());
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("settings saved"));
    expect(patchApp).toHaveBeenCalledWith("a1", { poll_enabled: true, poll_interval_seconds: 900 });
  });

  it("turns polling off without sending the interval", async () => {
    render(<SettingsTab app={makeApp({ poll_enabled: true, poll_interval_seconds: 600 })} onSaved={vi.fn()} />);
    expect(screen.getByLabelText("Check interval (minutes)")).toHaveValue(10);
    fireEvent.click(screen.getByRole("radio", { name: /push webhook/i }));
    fireEvent.click(saveButton());
    await vi.waitFor(() => expect(patchApp).toHaveBeenCalledWith("a1", { poll_enabled: false }));
  });

  it("shows the last delivery in words, when, and its commit", () => {
    render(
      <SettingsTab
        app={makeApp({
          last_webhook: { at: new Date(Date.now() - 2 * 3600_000).toISOString(), outcome: "accepted", commit: "f2777fb0123456789" },
        })}
        onSaved={vi.fn()}
      />,
    );
    const line = screen.getByTestId("last-delivery");
    expect(line).toHaveTextContent("Last delivery: 2 h ago · accepted: deploy scheduled (f2777fb)");
    expect(within(line).getByText("f2777fb")).toHaveAttribute("title", "f2777fb0123456789");
  });

  it("says when a delivery was refused, or none came", () => {
    const { rerender } = render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    expect(screen.getByText("Last delivery: none yet")).toBeInTheDocument();
    rerender(
      <SettingsTab
        app={makeApp({ last_webhook: { at: new Date().toISOString(), outcome: "bad_signature", commit: null } })}
        onSaved={vi.fn()}
      />,
    );
    expect(screen.getByTestId("last-delivery")).toHaveTextContent("refused: missing or bad signature");
  });

  it("shows the last poll and its error while polling", () => {
    render(
      <SettingsTab
        app={makeApp({ poll_enabled: true, last_polled_at: null, last_poll_error: "authentication failed for github.com" })}
        onSaved={vi.fn()}
      />,
    );
    expect(screen.getByText(/Last checked: not yet/)).toBeInTheDocument();
    expect(screen.getByText("The last check failed: authentication failed for github.com")).toBeInTheDocument();
  });
});

describe("SettingsTab webhook secret (an action of its own)", () => {
  it("generates a secret and shows it once, without the bar", async () => {
    const onSaved = vi.fn();
    render(<SettingsTab app={makeApp()} onSaved={onSaved} />);
    expect(screen.getByText(/^Not set/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Generate secret" }));
    expect(await screen.findByText("s3cret-value")).toBeInTheDocument();
    expect(screen.getByText(/won.t be shown again/)).toBeInTheDocument();
    expect(onSaved).toHaveBeenCalledWith("webhook secret generated");
    expect(queryBar()).not.toBeInTheDocument();
  });

  it("rotates and removes an existing secret, after confirmation", async () => {
    const onSaved = vi.fn();
    render(<SettingsTab app={makeApp({ webhook_secret_set: true })} onSaved={onSaved} />);
    expect(screen.getByText(/unsigned ones are refused/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Rotate secret" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove secret" }));
    const dialog = await screen.findByRole("dialog");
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

describe("SettingsTab hibernation", () => {
  it("rejects timeouts above the maximum and saves a valid one", async () => {
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("switch", { name: /sleep when idle/i }));
    const field = screen.getByLabelText("Idle timeout (hours)");
    expect(field).toHaveAttribute("placeholder", "2");
    expect(screen.getByText("platform default: 2h · maximum: 24h")).toBeInTheDocument();
    fireEvent.change(field, { target: { value: "48" } });
    expect(screen.getByText("must be at most 24h (platform maximum)")).toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
    fireEvent.change(field, { target: { value: "1.5" } });
    expect(bar()).toHaveTextContent("Runtime & storage › Sleep when idle, Idle timeout");
    fireEvent.click(saveButton());
    await vi.waitFor(() =>
      expect(patchApp).toHaveBeenCalledWith("a1", { hibernate_enabled: true, hibernate_after_seconds: 5400 }),
    );
  });

  it("falls back to generic hints before the platform limits are known", () => {
    me = undefined;
    render(<SettingsTab app={makeApp({ hibernate_enabled: true, poll_enabled: true })} onSaved={vi.fn()} />);
    expect(screen.getByLabelText("Idle timeout (hours)")).toHaveAttribute("placeholder", "platform default");
    expect(screen.getAllByText("leave blank to use the platform default")).toHaveLength(2);
  });
});

describe("SettingsTab persistent storage", () => {
  const storage = () => within(section("Runtime & storage"));

  it("isn't shown where the platform offers no storage, nor for static sites", () => {
    const { rerender } = render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    expect(screen.queryByText("Persistent storage")).not.toBeInTheDocument();
    me = makeMe({ storage_enabled: true });
    rerender(<SettingsTab app={makeApp({ app_type: "static", main_file: null, python_version: null })} onSaved={vi.fn()} />);
    expect(screen.queryByText("Persistent storage")).not.toBeInTheDocument();
  });

  it("adds a volume through the bar: a restart", async () => {
    me = makeMe({ storage_enabled: true, storage_max_size: "20Gi" });
    patchApp.mockResolvedValue(makeApp({ storage_size: "1Gi", restart_pending: true }));
    const onSaved = vi.fn();
    render(<SettingsTab app={makeApp()} onSaved={onSaved} />);
    expect(storage().getByText(/maximum: 20Gi/)).toBeInTheDocument();
    fireEvent.change(storage().getByLabelText(/size/i), { target: { value: "1Gi" } });
    expect(storage().getByText(/a few seconds of downtime/)).toBeInTheDocument();
    expect(bar()).toHaveTextContent("Runtime & storage › Persistent storage — saving restarts the app");
    fireEvent.click(saveButton());
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("settings saved — restart scheduled"));
    expect(patchApp).toHaveBeenCalledWith("a1", { storage_size: "1Gi" });
  });

  it("grows the volume, never shrinks it", async () => {
    me = makeMe({ storage_enabled: true });
    render(<SettingsTab app={makeApp({ storage_size: "1Gi" })} onSaved={vi.fn()} />);
    const size = storage().getByLabelText(/size/i);
    expect(size).toHaveValue("1Gi");
    fireEvent.change(size, { target: { value: "512Mi" } });
    expect(storage().getByText("can only grow (the volume has 1Gi)")).toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
    fireEvent.change(size, { target: { value: "1024Mi" } }); // the same size
    await vi.waitFor(() => expect(queryBar()).not.toBeInTheDocument());
  });

  it("shows the API's refusal by the field", async () => {
    me = makeMe({ storage_enabled: true });
    patchApp.mockRejectedValue(new Error("storage_size must be at most 10Gi (platform maximum)"));
    render(<SettingsTab app={makeApp({ storage_size: "1Gi" })} onSaved={vi.fn()} />);
    fireEvent.change(storage().getByLabelText(/size/i), { target: { value: "2Gi" } });
    fireEvent.click(saveButton());
    expect(await storage().findByText(/storage_size must be at most 10Gi/)).toBeInTheDocument();
  });

  it("describes an existing volume once the platform stops offering storage", () => {
    render(<SettingsTab app={makeApp({ storage_size: "1Gi" })} onSaved={vi.fn()} />);
    expect(storage().getByText(/so the volume can't grow/)).toBeInTheDocument();
    expect(storage().queryByLabelText(/size/i)).not.toBeInTheDocument();
  });
});

describe("SettingsTab danger zone", () => {
  it("says the volume and its data go with the app", async () => {
    render(<SettingsTab app={makeApp({ storage_size: "3Gi" })} onSaved={vi.fn()} />);
    expect(section("Danger zone")).toHaveTextContent(/and its persistent volume with all its data/);
    expect(section("Danger zone")).toHaveTextContent(/you.ll type my-app to confirm/);
    fireEvent.click(screen.getByRole("button", { name: "Delete app" }));
    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).getByText(
        'This also deletes its 3Gi volume and all the data on it. Type the app slug ("my-app") to confirm deletion.',
      ),
    ).toBeInTheDocument();
  });

  it("deletes the app after typing its slug, then goes home", async () => {
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Delete app" }));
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
    fireEvent.click(screen.getByRole("button", { name: "Delete app" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: /cancel/i }));
    expect(deleteApp).not.toHaveBeenCalled();
  });
});

describe("SettingsTab for viewers", () => {
  beforeEach(() => {
    me = makeMe({ role: "viewer", storage_enabled: true });
  });

  it("shows the values read-only, without the bar, the actions or the danger zone", () => {
    render(
      <SettingsTab
        app={makeApp({ tags: ["prod"], git_credential_name: "team-github", poll_enabled: true, storage_size: "1Gi" })}
        onSaved={vi.fn()}
      />,
    );
    expect(screen.getByLabelText("Branch")).toHaveAttribute("readonly");
    expect(screen.getByLabelText("Repository")).toHaveAttribute("readonly");
    expect(screen.getByLabelText("Repository access")).toHaveValue("team-github");
    expect(screen.getByText("prod")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Danger zone" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Danger zone" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /generate secret|rotate secret|delete app/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Webhook URL" })).not.toBeInTheDocument();
    expect(screen.getByText(/Only the app.s managers see the webhook URL/)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /push webhook/i })).toBeDisabled();
    expect(screen.getByRole("switch", { name: /sleep when idle/i })).toBeDisabled();
    expect(screen.queryByLabelText(/size/i)).not.toBeInTheDocument();

    // typing into a read-only field changes nothing to save
    change("Branch", "dev");
    expect(queryBar()).not.toBeInTheDocument();
  });

  it("can be made read-only by the page", () => {
    me = makeMe();
    render(<SettingsTab app={makeApp()} onSaved={vi.fn()} readOnly />);
    expect(screen.queryByRole("button", { name: "Delete app" })).not.toBeInTheDocument();
  });
});

describe("SettingsTab leave guard", () => {
  function Page() {
    return (
      <>
        <div role="tablist">
          <button role="tab" aria-selected="false" onClick={onTab}>
            Logs
          </button>
          <button role="tab" aria-selected="true">
            Settings
          </button>
        </div>
        <a href="/credentials" onClick={onLink}>
          Credentials
        </a>
        <SettingsTab app={makeApp()} onSaved={vi.fn()} />
      </>
    );
  }
  const onTab = vi.fn();
  const onLink = vi.fn((e: React.MouseEvent) => e.preventDefault());
  beforeEach(() => {
    onTab.mockReset();
    onLink.mockClear();
  });

  it("lets everything through without unsaved changes", () => {
    render(<Page />);
    fireEvent.click(screen.getByRole("tab", { name: "Logs" }));
    expect(onTab).toHaveBeenCalled();
    const e = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(e);
    expect(e.defaultPrevented).toBe(false);
  });

  it("asks before switching tabs, then discards and switches", async () => {
    render(<Page />);
    change("Branch", "dev");
    fireEvent.click(screen.getByRole("tab", { name: "Logs" }));
    expect(onTab).not.toHaveBeenCalled();
    const dialog = await screen.findByRole("dialog", { name: "Discard unsaved changes?" });
    expect(dialog).toHaveTextContent("Your changes to Branch aren't saved.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Discard changes" }));
    expect(onTab).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("Branch")).toHaveValue("main");
  });

  it("stays on the page when the user cancels, changes kept", async () => {
    render(<Page />);
    change("Branch", "dev");
    fireEvent.click(screen.getByText("Credentials"));
    expect(onLink).not.toHaveBeenCalled();
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: /cancel/i }));
    await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(onLink).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Branch")).toHaveValue("dev");
    // the current tab and a modified click (a new browser tab) aren't leaving
    fireEvent.click(screen.getByRole("tab", { name: "Settings" }));
    fireEvent.click(screen.getByText("Credentials"), { ctrlKey: true });
    expect(onLink).toHaveBeenCalledTimes(1);
  });

  it("asks the browser before unloading the page", () => {
    render(<Page />);
    change("Branch", "dev");
    const e = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(e);
    expect(e.defaultPrevented).toBe(true);
  });
});
