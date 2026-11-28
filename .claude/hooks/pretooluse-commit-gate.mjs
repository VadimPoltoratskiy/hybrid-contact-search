#!/usr/bin/env node
/**
 * PreToolUse hook — commit gate.
 *
 * Blocks `git commit` (via the Bash tool) unless the hermetic quality gate is green
 * whenever staged changes touch Python sources, tests or dependency files.
 * Gate: ruff check, ruff format --check, lint-imports, mypy, hermetic pytest
 * (`-m "not integration and not eval"` — integration needs Docker Atlas, eval is slow).
 * Exit 2 blocks the call and feeds stderr back as the reason; any other call exits 0.
 */
import { execSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

function readPayload() {
  try {
    return JSON.parse(readFileSync(0, "utf8"));
  } catch {
    return null;
  }
}

const payload = readPayload();
const command = payload?.tool_input?.command ?? "";
if (payload?.tool_name !== "Bash" || !/\bgit\s+(-c\s+\S+\s+)*commit\b/.test(command)) {
  process.exit(0);
}

const repoRoot = process.env.CLAUDE_PROJECT_DIR || payload?.cwd || process.cwd();

let staged;
try {
  staged = execSync("git diff --cached --name-only", { cwd: repoRoot, encoding: "utf8" })
    .split("\n")
    .filter(Boolean);
} catch {
  process.exit(0); // can't inspect index — don't block on plumbing failure
}

const GATED = [/^src\//, /^tests\//, /^pyproject\.toml$/, /^uv\.lock$/];
if (!staged.some((f) => GATED.some((re) => re.test(f)))) process.exit(0);
if (!existsSync(join(repoRoot, "pyproject.toml"))) process.exit(0);

const STEPS = [
  "uv run ruff check src tests",
  "uv run ruff format --check src tests",
  "uv run lint-imports",
  "uv run mypy src",
  'uv run pytest -q -m "not integration and not eval"',
];

for (const step of STEPS) {
  try {
    execSync(step, { cwd: repoRoot, stdio: "pipe", env: { ...process.env, HCS_MODEL_PROVIDER: "fake" } });
  } catch (err) {
    const output = (err.stdout?.toString() ?? "") + (err.stderr?.toString() ?? err.message ?? "");
    console.error(`\n[commit-gate] \`${step}\` FAILED — commit blocked.\n${output.slice(-3000)}`);
    process.exit(2);
  }
}
process.exit(0);
