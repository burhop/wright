# Standalone Wright development checks

Before pushing a feature branch for a pull request to `dev`, run `scripts/check-dev-push.ps1` on Windows or `sh scripts/check-dev-push.sh` on Unix. Use Python 3.11 or newer with the current security patches. Windows accepts `-Python` to select an interpreter. The Unix script accepts the `PYTHON` environment variable.

The gate builds the sdist and its wheel, checks their contents and installs the wheel in a new virtual environment. Before adding test dependencies, it runs the quickstart from the sdist with the installed `wright-workflow` command and verifies the file received by the second MCP provider. It uses the platform default launcher layout, including linked Python executables on Linux and macOS. Configure pip with a local wheelhouse for offline runs. Point the operating system's temporary directory at the desired build volume.

Open a draft pull request with the gate result and both artifact digests. CI builds one distribution pair and tests those same artifacts on Windows, Linux and macOS with Python 3.11 and 3.13. Review the installed test results before merging. Package publication requires its own release decision.

Before merging into `dev`, run `scripts/check-dev-merge.ps1` on Windows or `sh scripts/check-dev-merge.sh` on Unix. Before promoting `dev` into `main`, run `sh scripts/check-prod-merge.sh` (Git Bash on Windows). Both merge commands run the standalone package gate described above. Verify that the promotion PR has the reviewed `dev` tree, inspect changes to workflows for publishing effects, and wait for the full CI matrix. After merging, compare the Git tree IDs of `main` and the reviewed `dev` revision and run the README quickstart from a fresh checkout of `main`.

The 0.1.0.dev4 artifacts use Hatchling 1.31.0 and Windows line endings for the shipped source files. Git attributes preserve those exact example and source bytes across checkouts. The build step sets the wheel’s ZIP creator field to the Windows value on every host. Run `python .github/test_distribution.py --build` to produce this distribution pair. The verifier reads the supplied files unchanged and requires both filenames and SHA-256 digests to match `.github/shared-distributions.sha256`.

When package inputs change, select a new development version. Compare the archive members, metadata and file bytes against the previous reviewed artifacts. Build twice in separate clean directories, require both pairs to match, and record the new hashes for review. Keep generated bindings, run folders and local configuration outside the distribution.

Each installed job creates an empty virtual environment, records the engine's resolved runtime dependencies before adding pytest, and runs `pip check`. It checks imports in the installed Python files and loads each module from the wheel. During conformance the engine process rejects commercial module imports and external address lookups or connections. The two example MCP providers run as separate caller-configured stdio processes.

The quickstart gate starts each distinct configured Python launcher and verifies the active virtual environment reported by that process. This accepts alternate paths to the selected environment and detects a launcher that starts a different one. The normal handoff then exercises the example's pinned executable and provider files.

The gate uses the physical path of its own temporary directory for the quickstart. This matters on macOS, where the operating system can supply a temporary path under the `/var` symlink. The executor checks every component of the run path.
