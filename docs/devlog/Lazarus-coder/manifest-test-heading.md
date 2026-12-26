# Distinguish a hidden heading from the workspace path

**Decided** to give the hidden note a distinctive heading and check for that exact text. The manifest prints the project path, which can include `/private/` on macOS even when the file list is empty.

**Rejected** dropping the content assertion. The directory name and the heading check different parts of the output.
