# joseph-api contributor instructions

This package owns the shared data models, revision records, and runtime environment registry.
Keep it at the bottom of the dependency graph. It must import no other joseph package.
Keep public symbols importable and update the public contract alongside any contract change.

## Local checks

Run from the repository root with Python 3.11 or newer. The development checks match
`.github/workflows/ci.yml`.

```sh
check_dir=$(mktemp -d)
python3 -I .github/check_public.py
uv lock --check
UV_PROJECT_ENVIRONMENT="$check_dir/dev" uv sync --locked --extra dev
"$check_dir/dev/bin/pre-commit" run --all-files
"$check_dir/dev/bin/ruff" check src tests
"$check_dir/dev/bin/ruff" format --check src tests
"$check_dir/dev/bin/mypy"
"$check_dir/dev/bin/pytest" -q
```

Run `pre-commit run --all-files` and `pre-commit run --hook-stage pre-push --all-files`
as in CI. The public file check reads the Git index using Python 3 and Git. Update
`.github/public-files.allow` with file additions and removals. Keep files within 3,000
lines. Include the nonempty public wordlist. Review unpublished material separately.
Keep internal roadmap and tracker details out of public documentation and examples.

Build the wheel from the checkout and verify it in a separate, fresh environment.
Run the import check outside the source tree.

```sh
uv build --wheel --out-dir "$check_dir/wheels" .
python3 -m venv "$check_dir/clean"
(
  set -e
  cd "$check_dir"
  ./clean/bin/python -m pip install wheels/joseph_api-*.whl &&
  env -u PYTHONPATH ./clean/bin/python -c 'import joseph_api as api; assert all(hasattr(api, name) for name in api.__all__)'
)
```

## Dependencies and releases

Downstream repositories declare `joseph-api` by release tag string
`joseph-api @ git+<url>@vX.Y.Z`, the same string per consumer within a train's verified
combination, with the resolved full commit SHA recorded in the consumer's `uv.lock`. Use
`@main` only after confirming against this repository's remote that it has no tags. Before
the owner confirms the formal review the weekly train runs and every release is a patch, and
a patch carrying a breaking change is marked BREAKING in its release pull request and
Release notes. A repository not yet released under this rule may keep its existing declaration
until its next release or re-pin. The dependency policy is the `jeco-dependency-versioning`
skill in `joseph-dev`.

A release is one `release/vX.Y.Z` pull request from `main` that carries the version bump and
any re-pin. After it merges and the `main` CI is green on the merge commit, place the annotated
`vX.Y.Z` tag on that commit and create the GitHub Release with the changes since the previous
tag, the resolved dependency SHAs and the CI run. Bump the patch level when nothing of the API
changed, the minor level for backward-compatible API additions, and the major level for a
breaking change or a large rewrite. Before the formal review every release bumps the patch level
regardless of content. Never push a version bump to `main` directly.

Declare third-party dependencies with `>=` lower bounds; exact versions live in `uv.lock`.
Regenerate the lock in the same change as a dependency edit; CI fails when the lock is stale.

## Public contributions

- Use `codex/<topic>-<issue number>` for the branch. Keep planning and coordination in the owning internal
  issue. Public PRs require approval from a private-project lead.
- In the public documentation repository only, add new public-layer Markdown files to
  `public-layer.allow` in the same PR and keep each file at or below 200 lines.
- Scan public changes for vendor names, private paths and URLs, credentials, and proprietary
  strategy identifiers. Keep internal roadmap details and evidence out of public files and PR text.
- Record verification commands, results, exact repository SHAs, and CI run links in the owning
  internal issue. Keep raw logs, research evidence, and generated reports out of this repository.
  Follow the public evidence and claims contract in the public documentation repository.
