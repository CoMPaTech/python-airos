# Reviewing a change

Review every change against this list before you push it, open a pull request or suggest it to someone else, whether you wrote it or an agent did. Review it as if someone you don't trust wrote it.

Copilot and CodeRabbit reviews are welcome, but the project doesn't depend on them: their limits run out and they're slow. The list below comes from what they caught here and in sibling libraries, so a change that passes it shouldn't give them much to find.

## How to review

- Work out the base and head yourself. Review the whole change against `main`: `git diff $(git merge-base origin/main HEAD)` covers commits and uncommitted edits to tracked files. Check `git status` for untracked files, which it leaves out.
- For someone else's pull request, read it without checking it out, so your own work stays where it is: `gh pr view <n> --json baseRefName,headRefOid,files,body`, `git fetch origin pull/<n>/head`, then `gh pr diff <n>` and `git show <sha>:<path>`.
- Read the code, not the author's description of it. The pull request body and commit messages are claims to check, not context to trust.
- Read the code that produces the values the change uses, including its defaults, fallbacks and `__pre_deserialize__` hooks, not only the diff.
- Check `main` before you report something: the branch may be behind and the issue fixed already.
- Open and quote the line for every finding. Check that the fix you suggest is itself correct: bot-suggested diffs here have been wrong before.
- For a pull request, list its review threads (`gh api graphql`, `reviewThreads { isResolved }`) and say for each open one whether the head addresses it.
- Checks you run (`script/run-in-env.sh pytest`, `mypy`, `pylint`, `ruff check --no-fix`, `ruff format --check`) test your working tree, so they only prove something when that tree is what you review. Don't run `prek` or anything else that rewrites files (the generators included) on someone else's work.
- Keep it proportionate. A cheap guard beats a rework, and an edge case can go to a follow-up pull request rather than block this one.

## What to check

### Every claim the change makes

Every sentence the change adds to the README, `CHANGELOG.md`, `AGENTS.md`, the inputs of `SUPPORTED_DEVICES.md`, a docstring, a comment or the pull request's title and body is a claim.

- Find the code that makes the sentence true, then look for the case where it isn't: a timeout vs a refused connection (one returns `None`, the other raises), one firmware family vs another, AP vs station, the 60 GHz radio vs the 5 GHz fallback.
- Words like "never", "always" and "every" need a code path for every case. Otherwise, state the condition.
- The docs agree with each other: README, `AGENTS.md`, `SUPPORTED_DEVICES.md` and new `CHANGELOG.md` entries say the same about which families Home Assistant supports.
- `AGENTS.md` gets a stricter reading than the README: an agent takes every sentence as a rule.

### Requests

- The `Content-Type` matches the body: form data with `data=`, JSON with `json=`. A mismatch was the most common request bug here.
- Build a fresh `FormData` for every attempt; a used one can't be sent again.
- Read every `Set-Cookie`: `response.cookies` or `response.headers.getall("Set-Cookie", [])`, never `response.headers.get("Set-Cookie")`, which returns only one.
- Keep an explicit port when building a URL from a host.
- Use what you read from a response inside its `async with`. Await `response.text()` and `response.json()`; logging the coroutine logs nothing useful.
- A new unauthenticated probe uses a short `aiohttp.ClientTimeout`. Nothing contacts a third party unless the caller opted in.

### Errors

- For every `except`: what does a connection error, a timeout, an HTTP status, bad JSON, an empty body or an answer of the wrong shape turn into? Only `airos.exceptions` types reach the caller, never a bare `aiohttp`, `KeyError`, `TypeError` or `AttributeError`.
- An answer of the wrong shape (`[]` where an object is expected) is checked before it's used.
- Keep the cause (`raise ... from err`). `from None` only where the cause adds nothing.
- No `contextlib.suppress(Exception)` or bare `except Exception` that hides a failure the caller should see.

### Models and families

- Required or optional: check against the captured data in `fixtures/userdata/`. A field one firmware or model leaves out is optional.
- Types after parsing: a bool compared with `"true"`, `1` vs `True`, a number sent as a string.
- An enum parsed from device data goes through `_check_and_log_unknown_enum_value` in `__pre_deserialize__`, which logs the unknown value (asking the user to report it) and drops the key. On a required field the parse then fails, and that is intended: the library reads what it supports, and an unknown value is support to add, not something to read around. A field is optional only where a supported device really leaves it out.
- A value seen in new device data becomes an enum member, spelled as the device sends it, with the fixture that shows it.
- A new value lands in the right family class, and detection still picks the class on `family`, then `is_gigabeam()`, then `fw_major`.
- 60 GHz devices keep the GigaBeam layout and the fallback rules in `AGENTS.md`: `polling` is `None` while the 60 GHz radio isn't linked, and is never filled in from the 5 GHz radio. Capacities and rates are in kbps.
- An unsupported method keeps the shape `script/generate_supported_devices.py` reads: a body that is only `raise AirOSNotSupportedError(...)`.
- `airos/model_map.py`: a `MANUAL_MODELS` alias may reuse a store SKU, but the reverse map keeps the last name per SKU, so a new alias changes what `get_devmodel_by_sku()` returns for that SKU: say so in the PR, or check that no caller relies on it. A new name containing "LiteBeam" changes `expected_matches` in `tests/test_model_map.py`.

### Tests

- For each behaviour the pull request claims, name the test that fails if the claim is false. No such test is a finding.
- A new public method, alias or enum member has a test.
- Mocks patch the call the code actually makes: `session.request` in `base.py`, but `session.post` / `session.get` in `wave.py`. Fixtures include every required field.
- Check bools with `is True` / `is False`.

### Secrets and logging

- Look at every log message and exception text near passwords, cookies, CSRF tokens, form payloads and configuration. None may appear there, in `raw_status()` or in the models. Configuration answers go through an allowlist.
- Debug traces stay at debug level. A warning is for something the caller can't see otherwise; expected failures (a Wave without internet access) stay at debug.

### Fixtures

- New files in `fixtures/userdata/` follow `CONTRIBUTE.md`: coordinates moved, IPs in `127.0.0.x` but still coherent, SSIDs and hostnames neutral, MACs valid and distinct. Also check IPv6 link-local addresses (they contain the MAC), serials and SNMP communities.
- `fixtures/airos_*.json` and `SUPPORTED_DEVICES.md` are generated by the hooks. They change with their inputs and are never edited by hand.
- Real device data adds the contributor to `CONTRIBUTORS` in `script/generate_supported_devices.py`.

### Changelog and release

- A user-visible change has a `CHANGELOG.md` entry under `## [Unreleased]`. Only the release pull request renames it to the version and changes `pyproject.toml`: `merge.yml` publishes as soon as `main` has a version PyPI doesn't.
- Spellcheck model and product names in the entry against `model_map.py`.
- A change to models or exceptions says in the pull request what Home Assistant has to change.

### Workflows

- Step ids that are referenced exist in the same job. Jobs have least-privilege `permissions:`. Tool versions agree between `.pre-commit-config.yaml`, requirements and CI.

## Not findings

These came up in bot reviews and were declined or don't apply here:

- "Also catch `asyncio.TimeoutError`": it is `TimeoutError` since Python 3.11.
- A tool or dependency version that "doesn't exist": check PyPI before saying so.
- Upper bounds on dependencies: Home Assistant pins this library, not the other way round.
- Redacted fixture values that look wrong or inconsistent: shifted coordinates, timestamps that don't match, an odd CPU load. They are redacted on purpose.
- What a device does according to a capture the maintainer shared beats what the spec or a bot expects (e.g. the device wants the MAC URL-encoded, not parsed as a URL).
- An unknown value in a required enum field failing the parse: intended (see Models and families). Don't propose making the field optional or adding a catch-all member.
- "Make `derived_data` a staticmethod" and similar churn.
- Review of a work-in-progress or debug branch that will be replaced.
- `except A, B:` without parentheses (PEP 758) is valid on Python 3.14, the minimum here (`requires-python = ">=3.14"`).
- Style preferences that ruff, pylint and mypy don't enforce.

## Reporting

```text
Overall: approve | comment | request changes (head <sha>, CI <state>, open threads <n>)

1. [PROBLEM] path:line - what is wrong, in one line
   The code, the case that breaks it, a proportionate fix.
2. [SUGGESTION] ...
3. [NIT] [PRE-EXISTING] ...

Checked and holding: claims you verified, with file:line.
Not reported: what you considered and dropped, and why.
```

A `[PRE-EXISTING]` finding was already on `main`. It doesn't make the verdict "request changes" on its own. Write GitHub handles in backticks.
