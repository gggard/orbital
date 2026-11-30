A Streamlit app that crash-loops, for e2e/test_cluster_failures.py.

The app's main_file is this text file. The build succeeds (the file exists),
but `streamlit run` only accepts .py files: it exits with code 2 at every
start, so the app's pod goes into CrashLoopBackOff and Orbital must report
the app as deploy_failed (CLI exit code 8).
