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

// id, label, start command, health path, hint
const TEMPLATE_ROWS: readonly (readonly [string, string, string, string, string])[] = [
  ["gradio", "Gradio", "env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT python app.py", "/",
    "app.py calls demo.launch()"],
  ["dash", "Dash", "gunicorn app:server --bind 0.0.0.0:$PORT", "/",
    "app.py defines server = app.server; add gunicorn to your dependencies"],
  ["panel", "Panel", "panel serve app.py --address 0.0.0.0 --port $PORT --allow-websocket-origin=*", "/",
    "app.py marks its layout .servable()"],
  ["shiny", "Shiny for Python", "shiny run app.py --host 0.0.0.0 --port $PORT", "/",
    "app.py defines app"],
  ["fastapi", "FastAPI", "uvicorn main:app --host 0.0.0.0 --port $PORT", "/docs",
    "main.py defines app = FastAPI()"],
  ["flask", "Flask", "gunicorn app:app --bind 0.0.0.0:$PORT", "/",
    "app.py defines app = Flask(__name__); add gunicorn to your dependencies"],
  ["custom", "Other (custom command)", "", "/",
    "any command that serves HTTP on $PORT, on all interfaces (0.0.0.0)"],
];

export const PYTHON_TEMPLATES: readonly PythonTemplate[] = TEMPLATE_ROWS.map(
  ([id, label, command, healthPath, hint]) => ({ id, label, command, healthPath, hint }),
);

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
