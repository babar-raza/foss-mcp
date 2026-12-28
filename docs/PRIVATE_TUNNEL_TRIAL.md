# Private tunnel trial (G3/TC-931)

This is a **private, operator-only trial**, not the public launch. It exposes all 32 pilots of
`infra/hosting/pilots.txt` from this PC through the existing, already-hardened Cloudflare quick-tunnel
gateway (`infra/hosting/public/render.py`, `infra/hosting/public/compose.tunnel.yaml`), gated by a secret
key: every request must carry the right `X-Foss-Mcp-Key` header, or the gateway answers `401` - including
`/metrics` and `/readyz`, which have no route of their own.

The tool is `scripts/hosting/private_tunnel_trial.py`. It is run by hand, by the operator (or a later
supervisor turn), never by `gatectl review`'s own offline checks - those only prove the tool is correct
with pure, injected fakes; they never start a container or open a tunnel.

## Standing rule

Nothing in this flow is ever committed, logged, or printed except the public URL (only once the tunnel
actually opens) and the key file's own path - never the key's value. The keyed `nginx.conf` and the
compose override the script writes both live **outside this repository** (beside the key file), and are
never committed.

## Procedure

1. **Pick a key file location outside this repository** - an absolute path, e.g.
   `C:\Users\<you>\private\foss-mcp-trial.key` (Windows) or `/home/<you>/.foss-mcp-trial.key` (Linux/macOS).
   The script refuses a relative path or one that resolves inside this repository.

2. **Dry run first** - prints every docker/compose command this run would use and runs nothing:

   ```
   python scripts/hosting/private_tunnel_trial.py --key-file <path> --image <name:tag> --dry-run
   ```

3. **Run for real, without `--open-tunnel`**, to generate the key (if the file does not exist yet) and
   prove the local 401/404 matrix - this starts the pilot and gateway containers on loopback only; no
   tunnel, nothing public:

   ```
   python scripts/hosting/private_tunnel_trial.py --key-file <path> --image <name:tag>
   ```

   Before starting anything, the script checks, read-only, whether a container or compose project it
   would use already exists. If one is already **running**, it refuses to start a new stack and tells you
   to remove it yourself - it never stops a container it did not itself start.

   On success it tears the stack down again (nothing is left running) and prints the teardown command it
   used, for reference.

4. **Re-run with `--open-tunnel`** once step 3 has passed, to open the tunnel and prove the exact same
   401/404 matrix against the public URL:

   ```
   python scripts/hosting/private_tunnel_trial.py --key-file <path> --image <name:tag> --open-tunnel
   ```

   The tunnel is opened only after every local check in step 3 passes again inside this same run - never
   unconditionally. Every public request runs sequentially (concurrency 1), respecting `docs/RELEASE.md`'s
   `L-143` finding that the anonymous quick tunnel's own concurrency ceiling is what stalls under load;
   this trial stays under it rather than re-measuring or contesting that finding.

   On success, the script's own stdout prints:
   - the public `https://*.trycloudflare.com` URL,
   - the key file's path (never its contents),
   - one example of the connection header a real client (Claude Code, VS Code) would send:
     `X-Foss-Mcp-Key: <the key file's contents>`,
   - the proof results, and
   - the exact teardown command to close everything.

5. **Read the link and the key** yourself: open the key file at the path the script printed to get the
   key's value; give a client the public URL plus the `X-Foss-Mcp-Key` header built from that value.

6. **Tear everything down** with the exact command the script printed (also run automatically by the
   script itself in every outcome, including failure - this step is only for when the process was killed
   outright and could not run its own teardown):

   ```
   docker compose -p <project> --env-file <env file> -f infra/hosting/public/compose.yaml -f <override> [-f infra/hosting/public/compose.tunnel.yaml] down --volumes --remove-orphans
   ```

## Failure behaviour

If any check in the local or public matrix fails, or the tunnel's public URL cannot be read from its
container log in time, the script tears the whole stack down immediately and exits non-zero - it never
leaves a gateway or a tunnel open behind a known-failed key check.

## What this is not

- Not `scripts/release/public_url_proof.py` (a separate, gate-critical release proof this script does not
  import, modify, or share a compose project prefix with: `foss-mcp-trial-` here, `foss-mcp-proof-` there).
- Not a change to the committed `infra/hosting/public/nginx.conf`, `compose.yaml`, or `compose.tunnel.yaml`
  - those stay exactly what `render.render_nginx(pilots)` with no key renders, byte for byte.
- Not the public launch covered by `infra/helm/foss-mcp-pilots` (a separate, unrelated Kubernetes path).
