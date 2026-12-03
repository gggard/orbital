// Python web apps (issue #361): the frameworks the New app dialog has a start
// command for, and the checks the API makes on the command and health path
// (orbital.schemas), so the form can say what's wrong before submitting.
import type { AppType } from "./types";

export interface PythonTemplate {
  readonly id: string;
  readonly label: string;
  /** The start command, run from the repository root; $PORT is the app's port. */
  readonly command: string;
  readonly healthPath: string;
  /** What the app's code must do, if anything, shown under the command. */
  readonly hint: string;
}

export const PYTHON_TEMPLATES: readonly PythonTemplate[] = [
  {
    id: "gradio",
    label: "Gradio",
    command: "env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT python app.py",
    healthPath: "/",
    hint: "app.py calls demo.launch()",
  },
  {
    id: "dash",
    label: "Dash",
    command: "gunicorn app:server --bind 0.0.0.0:$PORT",
    healthPath: "/",
    hint: "app.py defines server = app.server; add gunicorn to your dependencies",
  },
  {
    id: "panel",
    label: "Panel",
    command: "panel serve app.py --address 0.0.0.0 --port $PORT --allow-websocket-origin=*",
    healthPath: "/",
    hint: "app.py marks its layout .servable()",
  },
  {
    id: "shiny",
    label: "Shiny for Python",
    command: "shiny run app.py --host 0.0.0.0 --port $PORT",
    healthPath: "/",
    hint: "app.py defines app",
  },
  {
    id: "fastapi",
    label: "FastAPI",
    command: "uvicorn main:app --host 0.0.0.0 --port $PORT",
    healthPath: "/docs",
    hint: "main.py defines app = FastAPI()",
  },
  {
    id: "flask",
    label: "Flask",
    command: "gunicorn app:app --bind 0.0.0.0:$PORT",
    healthPath: "/",
    hint: "app.py defines app = Flask(__name__); add gunicorn to your dependencies",
  },
  {
    id: "custom",
    label: "Other (custom command)",
    command: "",
    healthPath: "/",
    hint: "any command that serves HTTP on $PORT, on all interfaces (0.0.0.0)",
  },
];

/** The template whose command this is, else the custom one. */
export function templateFor(command: string): PythonTemplate {
  const custom = PYTHON_TEMPLATES[PYTHON_TEMPLATES.length - 1];
  return PYTHON_TEMPLATES.find((t) => t.command !== "" && t.command === command.trim()) ?? custom;
}

const MAX_START_COMMAND_LENGTH = 500;
const CONTROL_CHARS = /[\x00-\x1f\x7f]/;

/** Why the API would refuse this start command, or "" (schemas._start_command;
 * the quoting is left to the server, which splits it like a shell). */
export function startCommandError(command: string): string {
  const v = command.trim();
  if (!v) return "a start command is required";
  if (v.length > MAX_START_COMMAND_LENGTH)
    return `at most ${MAX_START_COMMAND_LENGTH} characters`;
  if (CONTROL_CHARS.test(v)) return "a single line, without control characters";
  if (v.startsWith("-")) return "start with a program name, not an option";
  return "";
}

const HEALTH_PATH_RE = /^\/[A-Za-z0-9._~!$&'()*+,;=:@%/?-]*$/;

/** Why the API would refuse this health path, or "" (schemas.HEALTH_PATH_RE). */
export function healthPathError(path: string): string {
  if (path.length > 200 || !HEALTH_PATH_RE.test(path))
    return "a URL path starting with /, without spaces";
  return "";
}

/** The app types' names, as the console shows them. */
export const APP_TYPE_LABELS: Record<AppType, string> = {
  streamlit: "Streamlit app",
  static: "Static site",
  python: "Python web app",
};
