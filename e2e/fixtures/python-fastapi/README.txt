A FastAPI app for the python app type (issue #361): e2e/test_cli_local.py runs
it with the command the platform generates; e2e/test_cluster_python_app.py
builds and runs it on the cluster. Its dependencies come from the repository
root's uv.lock (fastapi and uvicorn are control-plane dependencies), as a
python app's dependency file is looked for at the repository root; the start
command points uvicorn at this directory with --app-dir.
