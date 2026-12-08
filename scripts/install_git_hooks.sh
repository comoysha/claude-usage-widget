#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)"
cd "$REPO_ROOT"

HOOK_PATH="$(git rev-parse --git-path hooks/pre-push)"
mkdir -p "$(dirname "$HOOK_PATH")"

cat >"$HOOK_PATH" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

# Clear Git hook environment variables (e.g. GIT_DIR) so tests that create
# temporary git repositories in subprocesses do not inherit the outer repo.
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR \
      GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES

REPO_ROOT="$(git rev-parse --show-toplevel)"
cd "$REPO_ROOT"

echo "[pre-push] Running unit tests..."
python3 -m unittest discover -s tests -v
EOF

chmod +x "$HOOK_PATH"
echo "Installed pre-push hook at: $HOOK_PATH"
