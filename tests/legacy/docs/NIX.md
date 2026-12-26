# Nix package and releases

The same package includes the optional [Coordination v1 workflow editor](COORDINATION.md). Building it does not install a coordinator skill, authorize any project or register a hook.

The root [flake](../flake.nix) targets `x86_64-linux`. The package uses the `nixpkgs` revision in [flake.lock](../flake.lock). The desktop files, Python environment, Qt paths, Git and isolation helpers are assembled in [nix/package.nix](../nix/package.nix). The selected model clients must be installed separately.

## Check a checkout

Run from the root with Nix flakes enabled. In a Git checkout make new source files visible to Git before evaluating the flake.

```sh
nix flake check --no-update-lock-file --print-build-logs
nix build --no-update-lock-file .#agent-routes
nix run --no-update-lock-file . -- doctor
./result/bin/agent-routes panel
```

The default package and `#agent-routes` select the same derivation. The default app launches the CLI. [Checks](../nix/checks.nix) run the installed CLI in an isolated home, register a test host, verify the compatibility import and execute the Python suite against the packaged modules with offscreen Qt. Tests require no model credentials. To update dependencies intentionally, use `nix flake update nixpkgs` and review the lock change before rerunning the checks.

## Update the panel and MCP together

The Linux Qt panel and MCP server use the same packaged route queue. To run the [0.5.2 release](https://github.com/stslex/agent-routes/releases/tag/nix-v0.5.2), use `nix run github:stslex/agent-routes/nix-v0.5.2 -- panel`. For a persistent install, update the pinned source revision or flake input, rebuild the profile and restart the panel and host. Check `agent-routes hosts` for registrations pointing to an older store path. Existing route limits control parallelism, including when a route has more members than slots.

## Publish the Linux flake

[The Nix workflow](../.github/workflows/nix-flake.yml) supports two events.

| Event | Result |
|---|---|
| Run workflow in GitHub Actions | Check, build and run diagnostics. No publication. |
| Push a tag matching `nix-vMAJOR.MINOR.PATCH` | Require the version in `pyproject.toml`, run the same checks, then publish the tested revision. |

The tag makes a revision addressable by Nix as soon as it is pushed. A successful CI run adds the GitHub Release with a source archive containing the locked flake and a `SHA256SUMS` file. The build job has read-only repository access. Only the release job has write access. It rechecks the tag against the tested commit, uses `gh release create --verify-tag --latest=false` and never runs the application. This workflow publishes source. It does not host a binary cache or change a user's installed revision.

When preparing a release, verify the version, commit the source and lockfile, and check the release commit locally first. Push a dedicated tag when ready. For example, if the project version is `0.5.2` and this tag is unused, the commands would be

```sh
git tag -a nix-v0.5.2 -m 'Agent Routes for Nix 0.5.2'
git push origin refs/tags/nix-v0.5.2
```

Use a separate workflow and tag family such as `macos-v*` for macOS signing and distribution. Ordinary branch pushes and macOS tags do not trigger this workflow. A failed release job leaves the tag in place. Inspect the failed check before retrying. Use a new version for a different source revision.

## Consume a published revision

Replace the example tag with a published tag or a reviewed commit SHA.

```sh
nix run github:stslex/agent-routes/nix-v0.5.2 -- doctor
nix build github:stslex/agent-routes/nix-v0.5.2#agent-routes
```

A consuming flake can pin `inputs.agent-routes.url = "github:stslex/agent-routes/nix-v0.5.2";` and select `inputs.agent-routes.packages.x86_64-linux.default`. Review and retain the consuming lockfile. Existing callers can supply their own package set via [default.nix](../default.nix).

```nix
import source {
  inherit pkgs;
  # Optional runtime path to a public CA bundle
  openCodeCA = "/etc/ssl/certs/internal-ca.pem";
}
```

The release checksum covers the compressed file. For a `fetchTarball` pin, compute the unpacked content hash from a verified archive with `nix-prefetch-url --unpack`. Keep private keys, provider credentials, local history and project grants outside the Nix store. An MCP host that records a direct store path stays on that generation. Use a stable launcher or `register --command /absolute/path/to/agent-routes` for upgrades. See [the porting guide](PORTING.md) for runtime behavior.

See the [Nix flake check manual](https://nix.dev/manual/nix/stable/command-ref/new-cli/nix3-flake-check.html) and the [GitHub CLI release options](https://cli.github.com/manual/gh_release_create) for the commands used by CI.

### Verify untracked sources without changing the index

Use a fresh temporary source directory with the package inputs only. The explicit path reference includes new Python, QML and fixture files. This also avoids copying local credentials and unrelated checkout contents.

```sh
stage=$(mktemp -d)
git ls-files -co --exclude-standard -z -- agent_routes tests macOS/scripts nix flake.lock flake.nix pyproject.toml default.nix |
  tar --null -T - -cf - | tar -xf - -C "$stage"
nix flake check --no-update-lock-file --print-build-logs "path:$stage"
nix build --no-update-lock-file --no-link --print-out-paths "path:$stage#agent-routes"
```
