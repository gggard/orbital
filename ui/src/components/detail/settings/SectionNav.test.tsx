import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import SectionNav, { sectionAnchor } from "./SectionNav";
import type { SectionId } from "./form";

// a stand-in IntersectionObserver the test drives
class FakeObserver {
  static instances: FakeObserver[] = [];
  observed: Element[] = [];
  disconnected = false;
  constructor(
    readonly callback: IntersectionObserverCallback,
    readonly options?: IntersectionObserverInit,
  ) {
    FakeObserver.instances.push(this);
  }
  observe(el: Element) {
    this.observed.push(el);
  }
  disconnect() {
    this.disconnected = true;
  }
  unobserve() {}
  takeRecords() {
    return [];
  }
  // report these sections as in (or out of) the watched band
  report(states: Partial<Record<SectionId, boolean>>) {
    const entries = Object.entries(states).map(([id, isIntersecting]) => ({
      target: document.getElementById(sectionAnchor(id as SectionId))!,
      isIntersecting,
    }));
    act(() => this.callback(entries as unknown as IntersectionObserverEntry[], this as unknown as IntersectionObserver));
  }
}

const IDS: SectionId[] = ["source", "deploys", "runtime", "tags", "danger"];

function Page({ ids = IDS }: Readonly<{ ids?: SectionId[] }>) {
  return (
    <>
      <SectionNav ids={ids} />
      {ids.map((id) => (
        <section key={id} id={sectionAnchor(id)}>
          <h2 tabIndex={-1}>{id}</h2>
        </section>
      ))}
    </>
  );
}

const nav = () => within(screen.getByRole("navigation", { name: "Settings sections" }));
const current = () => nav().getAllByRole("link").filter((l) => l.getAttribute("aria-current") === "location");

beforeEach(() => {
  FakeObserver.instances = [];
  vi.stubGlobal("IntersectionObserver", FakeObserver);
});
afterEach(() => vi.unstubAllGlobals());

describe("SectionNav", () => {
  it("links to every section, the first current at first", () => {
    render(<Page />);
    expect(nav().getAllByRole("link").map((l) => l.getAttribute("href"))).toEqual([
      "#settings-source",
      "#settings-deploys",
      "#settings-runtime",
      "#settings-tags",
      "#settings-danger",
    ]);
    expect(current().map((l) => l.textContent)).toEqual(["Source"]);
  });

  it("lists only the sections given (viewers: no danger zone)", () => {
    render(<Page ids={["source", "deploys", "runtime", "tags"]} />);
    expect(nav().queryByRole("link", { name: "Danger zone" })).not.toBeInTheDocument();
  });

  it("highlights the first section in view as the page scrolls", () => {
    render(<Page />);
    const observer = FakeObserver.instances[0];
    expect(observer.observed.map((e) => e.id)).toEqual(IDS.map(sectionAnchor));
    expect(observer.options?.rootMargin).toMatch(/^-\d+px 0px -60% 0px$/);

    observer.report({ source: false, deploys: true, runtime: true });
    expect(current().map((l) => l.textContent)).toEqual(["Automatic deploys"]);
    observer.report({ deploys: false });
    expect(current().map((l) => l.textContent)).toEqual(["Runtime & storage"]);
    // nothing in the band (between two sections): the last one stays
    observer.report({ runtime: false });
    expect(current().map((l) => l.textContent)).toEqual(["Runtime & storage"]);
    observer.report({ danger: true });
    expect(current().map((l) => l.textContent)).toEqual(["Danger zone"]);
  });

  it("goes to a section on click: scrolls, focuses its heading, sets the hash", () => {
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    render(<Page />);
    fireEvent.click(nav().getByRole("link", { name: "Tags" }));
    expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth", block: "start" });
    expect(document.activeElement).toHaveTextContent("tags");
    expect(window.location.hash).toBe("#settings-tags");
    expect(current().map((l) => l.textContent)).toEqual(["Tags"]);
  });

  it("stops observing when unmounted", () => {
    const { unmount } = render(<Page />);
    unmount();
    expect(FakeObserver.instances[0].disconnected).toBe(true);
  });

  it("works without IntersectionObserver (the first stays current)", () => {
    vi.stubGlobal("IntersectionObserver", undefined);
    render(<Page />);
    expect(current().map((l) => l.textContent)).toEqual(["Source"]);
  });
});
