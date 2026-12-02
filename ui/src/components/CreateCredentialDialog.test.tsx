import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import CreateCredentialDialog from "./CreateCredentialDialog";
import { makeCredential, makeMe } from "@/test-utils/fixtures";
import type { Me } from "@/lib/types";

const createGitCredential = vi.fn();
let me: Me | undefined;
vi.mock("@/lib/api", () => ({
  useMe: () => ({ data: me }),
  useGroups: () => ({ data: { groups: ["team", "other"] } }),
  createGitCredential: (...a: unknown[]) => createGitCredential(...a),
}));

const create = () => screen.getByRole("button", { name: "Create" });
const type = (label: RegExp | string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

beforeEach(() => {
  createGitCredential.mockReset().mockResolvedValue(makeCredential({ name: "gh" }));
  me = makeMe();
});

function renderDialog() {
  const onClose = vi.fn();
  const onCreated = vi.fn();
  render(<CreateCredentialDialog open onClose={onClose} onCreated={onCreated} />);
  return { onClose, onCreated };
}

describe("CreateCredentialDialog", () => {
  it("creates a token for one app by default", async () => {
    const { onClose, onCreated } = renderDialog();
    expect(create()).toBeDisabled();
    type(/^name/i, " gh ");
    type(/^host/i, "github.com ");
    expect(create()).toBeDisabled(); // no token yet
    type("Token", " ghp_secret ");
    type(/username/i, "oauth2");
    fireEvent.click(create());

    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(createGitCredential).toHaveBeenCalledWith({
      name: "gh",
      kind: "https_token",
      host: "github.com",
      scope: "app",
      token: "ghp_secret",
      username: "oauth2",
    });
    expect(onClose).toHaveBeenCalled();
  });

  it("creates a deploy key for groups, the caller's by default", async () => {
    renderDialog();
    fireEvent.click(screen.getByRole("button", { name: "SSH deploy key" }));
    expect(screen.queryByLabelText("Token")).not.toBeInTheDocument();
    type(/^name/i, "deploy");
    type(/^host/i, "git.example.com");
    type("Private key", "KEY");
    expect(create()).toBeDisabled(); // no known_hosts yet
    type("Known hosts", "git.example.com ssh-ed25519 AAAA");
    fireEvent.click(screen.getByLabelText("The apps of groups"));
    expect(screen.getByText(/deploy any repository this credential can read/)).toBeInTheDocument();
    fireEvent.click(create());

    await vi.waitFor(() => expect(createGitCredential).toHaveBeenCalled());
    expect(createGitCredential.mock.calls[0][0]).toEqual({
      name: "deploy",
      kind: "ssh_key",
      host: "git.example.com",
      scope: "group",
      owner_groups: ["team"],
      private_key: "KEY",
      known_hosts: "git.example.com ssh-ed25519 AAAA",
    });
  });

  it("checks the name and the host before sending anything", () => {
    renderDialog();
    type(/^name/i, "-bad name");
    type(/^host/i, "https://github.com");
    type("Token", "t");
    expect(screen.getByText(/letters, digits/)).toBeInTheDocument();
    expect(screen.getByText(/no https:\/\/, port or path/)).toBeInTheDocument();
    expect(create()).toBeDisabled();
  });

  it("offers platform-wide credentials to admins only", () => {
    renderDialog();
    expect(screen.queryByLabelText(/every app/i)).not.toBeInTheDocument();
  });

  it("lets admins create platform-wide credentials", async () => {
    me = makeMe({ role: "admin" });
    renderDialog();
    type(/^name/i, "everyone");
    type(/^host/i, "github.com");
    type("Token", "ghp_x");
    fireEvent.click(screen.getByLabelText(/every app/i));
    expect(screen.getByText(/Every creator will be able/)).toBeInTheDocument();
    fireEvent.click(create());
    await vi.waitFor(() => expect(createGitCredential).toHaveBeenCalled());
    expect(createGitCredential.mock.calls[0][0]).toMatchObject({ scope: "platform" });
  });

  it("can't share without groups", () => {
    me = makeMe({ groups: [] });
    renderDialog();
    expect(screen.getByLabelText("The apps of groups")).toBeDisabled();
  });

  it("shows the API error and stays open", async () => {
    createGitCredential.mockRejectedValue(new Error("git credential name 'gh' already in use"));
    const { onClose } = renderDialog();
    type(/^name/i, "gh");
    type(/^host/i, "github.com");
    type("Token", "ghp_x");
    fireEvent.click(create());
    expect(await screen.findByText(/already in use/)).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });
});
