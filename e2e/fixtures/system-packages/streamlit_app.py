"""Shows the version of a Debian package installed from packages.txt."""

import subprocess

import streamlit as st

st.title("System packages")
st.code(subprocess.run(["tree", "--version"], capture_output=True, text=True).stdout)
