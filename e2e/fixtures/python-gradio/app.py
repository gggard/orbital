"""A Gradio app (issue #361), started from the repository root with
    env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT python e2e/fixtures/python-gradio/app.py
(the console's Gradio template, for an app.py at the root)."""

import os

import gradio as gr


def greet(name: str) -> str:
    return f"Hello, {name}!"


demo = gr.Interface(fn=greet, inputs="text", outputs="text")

if __name__ == "__main__":
    # under path routing, the prefix the app is served under
    demo.launch(root_path=os.environ.get("ORBITAL_BASE_PATH", ""))
