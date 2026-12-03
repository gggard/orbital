import { describe, expect, it } from "vitest";
import {
  APP_TYPE_LABELS,
  PYTHON_TEMPLATES,
  healthPathError,
  startCommandError,
  templateFor,
} from "./pythonApps";

describe("python app templates", () => {
  it("serve on $PORT, on all interfaces, with a valid health path", () => {
    for (const t of PYTHON_TEMPLATES.filter((t) => t.command)) {
      expect(t.command).toContain("$PORT");
      expect(t.command).toContain("0.0.0.0");
      expect(startCommandError(t.command)).toBe("");
      expect(healthPathError(t.healthPath)).toBe("");
    }
  });

  it("are recognised from their command, else custom", () => {
    expect(templateFor(" gunicorn app:server --bind 0.0.0.0:$PORT ").id).toBe("dash");
    expect(templateFor("python serve.py").id).toBe("custom");
    expect(templateFor("").id).toBe("custom");
  });
});

describe("startCommandError", () => {
  it.each([
    ["", "required"],
    ["  ", "required"],
    ["python a.py\nrm x", "single line"],
    ["-m http.server", "not an option"],
    ["x".repeat(501), "at most 500"],
  ])("refuses %j", (command, message) => {
    expect(startCommandError(command)).toContain(message);
  });

  it("accepts a command with quotes (the server splits it)", () => {
    expect(startCommandError(`python -c 'print("hi")'`)).toBe("");
  });
});

describe("healthPathError", () => {
  it.each(["/", "/healthz", "/api/ping?full=1"])("accepts %j", (path) => {
    expect(healthPathError(path)).toBe("");
  });
  it.each(["", "healthz", "/a b", "/" + "a".repeat(200)])("refuses %j", (path) => {
    expect(healthPathError(path)).not.toBe("");
  });
});

it("names every app type", () => {
  expect(APP_TYPE_LABELS).toEqual({
    streamlit: "Streamlit app",
    static: "Static site",
    python: "Python web app",
  });
});
