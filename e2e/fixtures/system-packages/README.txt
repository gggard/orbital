A Streamlit app that needs a Debian package, for
e2e/test_cluster_system_packages.py (issue #362).

packages.txt lists `tree`, which the e2e platform allows
(builds.systemPackages.allowed in e2e/minikube-values.yaml): the build
installs it, and the app runs `tree --version`. not-allowed/ is the same app
asking for a package the platform doesn't allow: its build fails.
