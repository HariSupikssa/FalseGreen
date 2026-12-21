"""Patch capture: manifest before/after, new-test-file-only, patch builder.

Plain `git diff` misses new untracked test files, so capture compares a
filesystem manifest (covers staged + untracked alike). Types are checked
with lstat BEFORE opening: symlinks, directory links, special files and
non-regular files are rejected without being read. The single added file
must match schemas/candidate-result.schema.json: tests/test_<name>.py,
regular, UTF-8, non-binary. build_new_file_patch() emits a unified diff
that applies to the original tree; verify_patch_tree() re-checks the
resulting tree against the same gate.
"""
import hashlib
import os
import re
import stat as statmod

TEST_FILE_RE = re.compile(r"^tests/test_[a-z0-9_]+\.py$")


def _is_link_or_special(full: str) -> bool:
    st = os.lstat(full)
    if statmod.S_ISLNK(st.st_mode):
        return True
    return not statmod.S_ISREG(st.st_mode)


def manifest(root: str) -> dict:
    out: dict = {}
    for dirpath, dirnames, filenames in os.walk(root):  # followlinks=False default
        for dname in list(dirnames):
            full_d = os.path.join(dirpath, dname)
            if os.path.islink(full_d):
                rel_d = os.path.relpath(full_d, root).replace(os.sep, "/")
                out[rel_d + "/"] = "link:dir"
                dirnames.remove(dname)
        for name in filenames:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if ".git/" in rel or rel.startswith("runs/work"):
                continue
            if _is_link_or_special(full):
                out[rel] = "link:file" if os.path.islink(full) else "special:file"
                continue
            with open(full, "rb") as fh:
                out[rel] = hashlib.sha256(fh.read()).hexdigest()
    return out


def capture(before: dict, after: dict) -> dict:
    added = {k: v for k, v in after.items() if k not in before}
    changed = {k: v for k, v in after.items() if k in before and before[k] != v}
    removed = [k for k in before if k not in after]
    return {"added": added, "changed": changed, "removed": removed}


def check_new_test_only(delta: dict, root: str = "") -> list:
    reasons: list = []
    if len(delta["added"]) != 1:
        reasons.append(f"expected exactly one new file, got {len(delta['added'])}")
    for path, tag in list(delta["added"].items()) + list(delta["changed"].items()):
        if ".." in path or path.startswith("/"):
            reasons.append(f"unsafe-path: {path}")
        if tag.startswith(("link:", "special:")):
            reasons.append(f"file-type: {path}")
        if not TEST_FILE_RE.match(path):
            reasons.append(f"out-of-scope: {path}")
        if root and delta["added"].get(path) is not None and TEST_FILE_RE.match(path):
            full = os.path.join(root, path.replace("/", os.sep))
            if _is_link_or_special(full):
                reasons.append(f"file-type: {path}")
            else:
                with open(full, "rb") as fh:
                    data = fh.read()
                if b"\x00" in data:
                    reasons.append(f"binary-content: {path}")
                try:
                    data.decode("utf-8")
                except UnicodeDecodeError:
                    reasons.append(f"not-utf8: {path}")
    if delta["changed"] or delta["removed"]:
        reasons.append("production-edit: tracked files changed or removed")
    return reasons


def build_new_file_patch(path: str, content: str) -> str:
    lines = content.splitlines()
    body = "".join(f"+{line}\n" for line in lines)
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n"
            f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n{body}")


def verify_patch_tree(before_manifest: dict, patched_manifest: dict, root: str) -> list:
    """Re-run the FULL gate (incl. file-type and content checks) on the
    tree produced by applying the patch, with its real root."""
    return check_new_test_only(capture(before_manifest, patched_manifest), root)
