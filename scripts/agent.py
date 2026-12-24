"""Run Claude Code or Codex on subscription credentials; standard library only.

Agents get no shell-granted credentials, no GitHub token and no metered API key: the
child environment is an allowlist plus the one subscription token its provider needs.
"""

import argparse
import base64
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from common import ROOT, load, summary, table

CREDENTIAL = {"claude": "CLAUDE_CODE_OAUTH_TOKEN", "codex": "CODEX_ACCESS_TOKEN"}
MODEL = {"claude": "AGENT_CLAUDE_MODEL", "codex": "AGENT_CODEX_MODEL"}
LOCAL_LOGIN = "REPO_INDEX_LOCAL_LOGIN"
PASS_ENV = (
    "PATH",
    "HOME",
    "USER",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "CODEX_HOME",
    "CLAUDE_CONFIG_DIR",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "https_proxy",
    "http_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "NODE_EXTRA_CA_CERTS",
)
READ_TOOLS = "Read,Glob,Grep"
EDIT_TOOLS = READ_TOOLS + ",Edit,Write"


class AgentError(RuntimeError):
    """No provider produced a usable answer."""


class SecretLeak(RuntimeError):
    """Agent output contains one of its own credentials."""


def available(provider):
    """A provider is usable with its CI token, or a CLI login on the owner's own machine."""
    if os.getenv(CREDENTIAL[provider]):
        return True
    # Interactive logins must not be exported to CI for a public repository.
    return os.getenv(LOCAL_LOGIN) == "1" and not os.getenv("GITHUB_ACTIONS")


def secrets():
    found = [os.environ[name] for name in CREDENTIAL.values() if os.getenv(name)]
    return [form for s in found for form in (s, base64.b64encode(s.encode()).decode().rstrip("="))]


def redact(text):
    for secret in secrets():
        text = text.replace(secret, "[redacted]")
    return text


def assert_no_secrets(text):
    if any(secret in text for secret in secrets()):
        raise SecretLeak("Agent output contained a credential; discarded")


def child_env(provider):
    env = {k: os.environ[k] for k in PASS_ENV if k in os.environ}
    if token := os.getenv(CREDENTIAL[provider]):
        env[CREDENTIAL[provider]] = token
    if provider == "claude":
        env.update(CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", CLAUDE_CODE_SUBPROCESS_ENV_SCRUB="1")
    return env


def binary(provider):
    pinned = ROOT / "tools/node_modules/.bin" / provider
    return str(pinned) if pinned.exists() else provider


def command(provider, cwd, schema, edit, max_turns, scratch):
    model = os.getenv(MODEL[provider])
    if provider == "claude":
        # --restricted ignores the target's settings, hooks and MCP servers and confines
        # file tools to cwd. --bare cannot be used: it ignores subscription tokens.
        tools = EDIT_TOOLS if edit else READ_TOOLS
        args = [
            binary("claude"),
            "-p",
            "--restricted",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--permission-mode",
            "dontAsk",
            "--tools",
            tools,
            "--allowedTools",
            tools,
            "--max-turns",
            str(max_turns),
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(schema),
        ]
        return args + (["--model", model] if model else [])
    schema_file = scratch / "schema.json"
    schema_file.write_text(json.dumps(schema), encoding="utf-8")
    args = [
        binary("codex"),
        "exec",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--skip-git-repo-check",
        "--sandbox",
        "workspace-write" if edit else "read-only",
        "--web-search",
        "disabled",
        "--color",
        "never",
        "-c",
        'shell_environment_policy.inherit="core"',
        "-c",
        "sandbox_workspace_write.network_access=false",
        "--output-schema",
        str(schema_file),
        "--output-last-message",
        str(scratch / "answer.json"),
        "-C",
        str(cwd),
    ]
    return args + (["--model", model] if model else []) + ["-"]


def execute(args, prompt, cwd, env, timeout):
    """Run with a hard timeout that also stops anything the CLI spawned."""
    try:
        process = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
    except OSError as error:
        raise AgentError(f"cannot start CLI ({type(error).__name__})") from None
    try:
        out, err = process.communicate(prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise AgentError(f"timed out after {timeout}s") from None
    return process.returncode, out, err


def check_schema(value, schema, where="answer"):
    """Validate the JSON Schema subset the prompts use."""
    kinds = {"object": dict, "array": list, "string": str, "boolean": bool}
    kind = schema["type"]
    if kind not in kinds or not isinstance(value, kinds[kind]):
        raise AgentError(f"{where} is not a {kind}")
    if "enum" in schema and value not in schema["enum"]:
        raise AgentError(f"{where} is outside its allowed values")
    if kind == "object":
        if set(value) != set(schema["properties"]):
            raise AgentError(f"{where} has unexpected or missing fields")
        for name, child in schema["properties"].items():
            check_schema(value[name], child, f"{where}.{name}")
    if kind == "array":
        for item in value:
            check_schema(item, schema["items"], f"{where}[]")
    return value


def answer(provider, code, out, err, scratch):
    if provider == "claude":
        try:
            envelope = json.loads(out)
        except ValueError:
            raise AgentError(f"exit {code}: {redact(err or out)[-300:].strip()}") from None
        if code or envelope.get("is_error") or "structured_output" not in envelope:
            raise AgentError(
                redact(str(envelope.get("result") or envelope.get("subtype") or "no structured output"))[:300]
            )
        return envelope["structured_output"]
    if code:
        raise AgentError(f"exit {code}: {redact(err)[-300:].strip()}")
    try:
        return json.loads((scratch / "answer.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise AgentError("no structured output") from None


def run(prompt, schema, cwd, edit=False, order=None, reset=None):
    """Ask providers in order until one gives a valid answer. Returns (provider, answer).

    reset() is called before a fallback so a partial edit never mixes with the next provider's.
    """
    policy = load("catalog/maintenance.json")["agent"]
    limits = policy["limits"]
    order = [p for p in (order or policy["providers"]) if available(p)]
    if not order:
        raise AgentError("no subscription credential configured (" + " or ".join(CREDENTIAL.values()) + ")")
    failures = []
    for provider in order:
        with tempfile.TemporaryDirectory(prefix="repo-index-agent-") as directory:
            scratch = Path(directory)
            try:
                args = command(provider, cwd, schema, edit, limits["max_turns"], scratch)
                code, out, err = execute(args, prompt, cwd, child_env(provider), limits["agent_timeout_minutes"] * 60)
                result = check_schema(answer(provider, code, out, err, scratch), schema)
                assert_no_secrets(json.dumps(result, ensure_ascii=False))
                return provider, result
            except AgentError as error:
                failures.append(f"{provider}: {error}")
                print(f"::warning::{failures[-1]}".replace("\n", " "), file=sys.stderr)
        if reset:
            reset()
    raise AgentError("; ".join(failures))


def untrusted(label, text):
    """Fence third-party text behind a boundary it cannot predict."""
    boundary = os.urandom(8).hex()
    return f"<untrusted-{label} id={boundary}>\n{text}\n</untrusted-{label} id={boundary}>"


def plain(text, limit):
    """Make model text safe to publish: one line, no markup, links, HTML or mentions."""
    text = re.sub(r"(?i)\bhttps?://|\bwww\.", "", text)
    text = re.sub(r"\s+", " ", re.sub(r"[<>\[\]`|]", " ", text)).strip()
    text = re.sub(r"@(?=\w)", "@\u200b", text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def main():
    parser = argparse.ArgumentParser(description="Check subscription credentials and pinned CLIs")
    parser.add_argument("--ping", action="store_true", help="make one tiny request per available provider")
    options = parser.parse_args()
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["status"],
        "properties": {"status": {"type": "string", "enum": ["ok"]}},
    }
    healthy, rows = 0, []

    def report(provider, state):
        print(f"{provider}: {state}")
        rows.append((provider, plain(state, 300)))

    for provider in CREDENTIAL:
        if not available(provider):
            report(provider, "not configured")
            continue
        if not options.ping:
            report(provider, "credential present")
            healthy += 1
            continue
        with tempfile.TemporaryDirectory() as directory:
            try:
                run('Reply with status "ok".', schema, directory, order=[provider])
                report(provider, "working")
                healthy += 1
            except AgentError as error:
                report(provider, f"FAILED - {error}")
    summary("## Agent credentials\n\n" + table(["Provider", "Result"], rows))
    return 0 if healthy else 1


if __name__ == "__main__":
    raise SystemExit(main())
