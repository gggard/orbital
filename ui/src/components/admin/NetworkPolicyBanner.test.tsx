import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import NetworkPolicyBanner from "./NetworkPolicyBanner";
import type { NetworkPolicyCheckOut } from "@/lib/types";

function check(overrides: Partial<NetworkPolicyCheckOut>): NetworkPolicyCheckOut {
  return {
    status: "enforced",
    isolated: true,
    message: "NetworkPolicies are enforced.",
    detail: null,
    checked_at: "2026-11-30T12:00:00Z",
    ...overrides,
  };
}

describe("NetworkPolicyBanner", () => {
  it("says plainly that isolation isn't enforced when the probe got through", () => {
    render(
      <NetworkPolicyBanner
        check={check({
          status: "not_enforced",
          isolated: false,
          message: "Tenant isolation is not enforced: a probe pod reached the control plane.",
          detail: "reached http://cp:8000/healthz",
        })}
      />,
    );
    const banner = screen.getByTestId("network-policy-banner");
    expect(banner).toHaveTextContent("Tenant isolation is not enforced");
    expect(banner).toHaveTextContent("a probe pod reached the control plane");
    expect(banner).toHaveTextContent("reached http://cp:8000/healthz");
    expect(screen.getByRole("alert")).toHaveClass("MuiAlert-colorError");
  });

  it("warns when NetworkPolicies are disabled", () => {
    render(
      <NetworkPolicyBanner
        check={check({ status: "disabled", isolated: false, message: "policies are disabled" })}
      />,
    );
    expect(screen.getByTestId("network-policy-banner")).toHaveTextContent("policies are disabled");
  });

  it("shows a warning when the check could not run", () => {
    render(
      <NetworkPolicyBanner
        check={check({ status: "error", isolated: null, message: "could not check" })}
      />,
    );
    expect(screen.getByText("NetworkPolicy check failed")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveClass("MuiAlert-colorWarning");
  });

  it.each(["enforced", "pending", "not_checked"] as const)("stays hidden when %s", (status) => {
    const { container } = render(<NetworkPolicyBanner check={check({ status })} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("stays hidden without data", () => {
    const { container } = render(<NetworkPolicyBanner check={undefined} />);
    expect(container).toBeEmptyDOMElement();
  });
});
