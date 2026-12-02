import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import CredentialsPage from "./page";
import { makeApp, makeCredential, makeMe } from "@/test-utils/fixtures";
import type { AppOut, GitCredentialOut, Me } from "@/lib/types";

const mutate = vi.fn();
const deleteGitCredential = vi.fn();
const createGitCredential = vi.fn();
let state: { data?: GitCredentialOut[]; error?: Error; isLoading: boolean };
let apps: AppOut[] = [];
let me: Me | undefined;
vi.mock("@/lib/api", () => ({
  useGitCredentials: () => ({ ...state, mutate }),
  useApps: () => ({ data: apps }),
  useMe: () => ({ data: me }),
  useGroups: () => ({ data: { groups: ["team", "other"] } }),
  deleteGitCredential: (...a: unknown[]) => deleteGitCredential(...a),
  createGitCredential: (...a: unknown[]) => createGitCredential(...a),
}));

beforeEach(() => {
  mutate.mockReset();
  deleteGitCredential.mockReset().mockResolvedValue({ status: "deleted" });
  createGitCredential.mockReset().mockResolvedValue(makeCredential({ name: "new-one" }));
  state = { data: [], isLoading: false };
  apps = [];
  me = makeMe();
});

const row = (name: string) => screen.getByText(name).closest("tr") as HTMLElement;

describe("CredentialsPage list", () => {
  it("shows a skeleton while loading", () => {
    state = { isLoading: true };
    const { container } = render(<CredentialsPage />);
    expect(container.querySelector(".MuiSkeleton-root")).toBeInTheDocument();
  });

  it("shows the empty state, and the API error", () => {
    state = { data: [], isLoading: false, error: new Error("boom") };
    render(<CredentialsPage />);
    expect(screen.getByText("No git credentials yet.")).toBeInTheDocument();
    expect(screen.getByText(/control plane unreachable: boom/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /create a credential/i })).toBeInTheDocument();
  });

  it("says what each credential is, who may use it and which apps do", () => {
    apps = [makeApp({ id: "app-1", slug: "sales" })];
    state = {
      isLoading: false,
      data: [
        makeCredential({ id: "c1", name: "team-github", apps: ["sales", "hidden-from-list"],
                         last_used_at: new Date(Date.now() - 3 * 3600_000).toISOString() }),
        makeCredential({ id: "c2", name: "deploy-key", kind: "ssh_key", scope: "app", owner_groups: [] }),
        makeCredential({ id: "c3", name: "everyone", scope: "platform", owner_groups: [],
                         username: "oauth2", host: "gitlab.example.com" }),
      ],
    };
    render(<CredentialsPage />);
    const team = within(row("team-github"));
    expect(team.getByText("HTTPS token")).toBeInTheDocument();
    expect(team.getByText("Apps of team")).toBeInTheDocument();
    expect(team.getByText("3 hours ago")).toBeInTheDocument();
    expect(team.getByRole("link", { name: "sales" })).toHaveAttribute("href", "/apps/app-1");
    expect(team.getByText("hidden-from-list")).toBeInTheDocument(); // listed, no link
    expect(team.queryByRole("link", { name: "hidden-from-list" })).not.toBeInTheDocument();

    const key = within(row("deploy-key"));
    expect(key.getByText("SSH deploy key")).toBeInTheDocument();
    expect(key.getByText("One app (not attached yet)")).toBeInTheDocument();
    expect(key.getByText("never")).toBeInTheDocument();
    expect(within(row("everyone")).getByText("HTTPS token · oauth2")).toBeInTheDocument();
    expect(within(row("everyone")).getByText("gitlab.example.com")).toBeInTheDocument();
  });
});

describe("CredentialsPage delete", () => {
  it("is offered only where the API would allow it, and not while in use", () => {
    state = {
      isLoading: false,
      data: [
        makeCredential({ id: "c1", name: "used", apps: ["sales"] }),
        makeCredential({ id: "c2", name: "free" }),
        makeCredential({ id: "c3", name: "theirs", owner_groups: ["other"] }),
        makeCredential({ id: "c4", name: "platform", scope: "platform", owner_groups: [] }),
      ],
    };
    render(<CredentialsPage />);
    expect(within(row("used")).getByRole("button", { name: "delete used" })).toBeDisabled();
    expect(within(row("free")).getByRole("button", { name: "delete free" })).toBeEnabled();
    expect(within(row("theirs")).queryByRole("button")).not.toBeInTheDocument();
    expect(within(row("platform")).queryByRole("button")).not.toBeInTheDocument();
  });

  it("deletes after confirmation and refreshes the list", async () => {
    state = { isLoading: false, data: [makeCredential({ id: "c2", name: "free" })] };
    render(<CredentialsPage />);
    fireEvent.click(screen.getByRole("button", { name: "delete free" }));
    expect(screen.getByText(/revoke it at the git host too/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await vi.waitFor(() => expect(deleteGitCredential).toHaveBeenCalledWith("c2"));
    expect(mutate).toHaveBeenCalled();
    expect(await screen.findByText('Deleted "free"')).toBeInTheDocument();
  });

  it("shows the API's refusal", async () => {
    deleteGitCredential.mockRejectedValue(new Error("git credential 'free' is used by 1 app(s)"));
    state = { isLoading: false, data: [makeCredential({ id: "c2", name: "free" })] };
    render(<CredentialsPage />);
    fireEvent.click(screen.getByRole("button", { name: "delete free" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByText(/is used by 1 app/)).toBeInTheDocument();
  });
});

describe("CredentialsPage roles", () => {
  it("viewers see the list, but can't create or delete", () => {
    me = makeMe({ role: "viewer", can_create: false });
    state = { isLoading: false, data: [makeCredential({ name: "team-github" })] };
    render(<CredentialsPage />);
    expect(screen.queryByRole("button", { name: /new credential/i })).not.toBeInTheDocument();
    expect(within(row("team-github")).queryByRole("button")).not.toBeInTheDocument();
  });

  it("creates a credential from the dialog and refreshes the list", async () => {
    render(<CredentialsPage />);
    fireEvent.click(screen.getByRole("button", { name: /new credential/i }));
    const dialog = within(screen.getByRole("dialog"));
    fireEvent.change(dialog.getByLabelText(/^name/i), { target: { value: "new-one" } });
    fireEvent.change(dialog.getByLabelText(/^host/i), { target: { value: "github.com" } });
    fireEvent.change(dialog.getByLabelText("Token"), { target: { value: "ghp_x" } });
    fireEvent.click(dialog.getByRole("button", { name: "Create" }));
    await vi.waitFor(() => expect(createGitCredential).toHaveBeenCalled());
    expect(mutate).toHaveBeenCalled();
    expect(await screen.findByText('Created "new-one"')).toBeInTheDocument();
  });
});
