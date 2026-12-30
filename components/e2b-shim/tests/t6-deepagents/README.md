# T6 · Deep Agents order summary

A standalone client for the [candidate in OpenSandbox #2839](https://github.com/opensandbox-group/OpenSandbox/issues/2839#issuecomment-7666283557). One explicit run requests one disposable sandbox. It uploads three synthetic UTF-8 orders, runs `awk` via `langchain_e2b.E2BSandbox`, checks the downloaded bytes and calls `kill`. No model, cloud account or cluster credentials are needed on the client.

## 1. Check the client offline

From the extracted directory on Linux x86_64, use Bash and CPython 3.12. Dependency installation needs a package source. The tests use a local HTTP recorder and synthetic credentials. They make no sandbox allocations.

```bash
sha256sum -c SHA256SUMS
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --only-binary=:all: -r requirements.txt
python -m pip check
python -m unittest -v test_orders
```

Stop on any failure. For an offline install, run `python -m pip download --only-binary=:all: -r requirements.txt -d wheels` on a connected machine with matching Python, OS, architecture and libc. Transfer the wheels and add `--no-index --find-links=./wheels` to the install command.

## 2. Check the approved deployment

Use a disposable Fast Sandbox deployment on Linux/amd64 KVM with an agreed shim, server and envd-only template. The adapter and router must already serve the SDK routes. A successful `/healthz` check alone is insufficient. The template needs a non-root default user with a writable working directory, a login shell, `awk` and no existing `orders.csv` or `summary.csv` there. The client defaults to `/home/user`; set `T6_WORKDIR='/home/ubuntu'` for templates whose default user is `ubuntu` (such as the reference envd-only template).

Replace both example hosts and the template alias. Use HTTPS with trusted certificates, or an approved tunnel ending on loopback. The adapter URL must end in `/compat/e2b`. The router URL must be an origin without a path prefix. Enter a dedicated **shim** API key at the hidden prompt.

```bash
set +x
umask 077
export T6_API_URL='https://adapter.example.invalid/compat/e2b'
export T6_ROUTER_URL='https://router.example.invalid'
export T6_TEMPLATE='base'
# Optional: defaults to /home/user; set to /home/ubuntu for the reference envd-only template
export T6_WORKDIR='/home/ubuntu'
read -r -s -p 'Test shim API key > ' T6_API_KEY
echo
export T6_API_KEY
python orders.py
```

`"result": "ready"` means the local dependency pins, imports and settings passed. This command makes no requests. It cannot verify reachability, credentials, template state or KVM. The CLI passes explicit URL and key overrides to the stock E2B SDK. Its debug shortcut is disabled.

## 3. Run one trial

Have the operator confirm the template is warm before this command. Use a fresh output name for each trial.

```bash
python orders.py --run warm > warm.json
rc=$?
cat warm.json
echo "exit=$rc"
unset T6_API_KEY
```

For a separately approved cold trial, prepare and confirm the cold state first. Repeat step 2 and substitute `python orders.py --run cold > cold.json` and `cat cold.json` in step 3. The label records the operator's choice. It never warms, evicts or inspects a template. `fixture` is reserved for simulated allocation.

A **pass** requires exit status 0, `result=pass`, `command_exit=0`, an exact match for the following LF-terminated bytes and `delete=acknowledged`.

```csv
paid_orders,total_cents
2,1275
```

| Observation | Action |
| --- | --- |
| Exit 2, `result=invalid` | Fix the named field or package before allocating. |
| Exit 1, `result=fail` | Preserve the first failure, phase durations and any separate `delete_failure`. |
| `delete=no_handle` | Creation returned no usable handle. Check adapter and native state for an orphan before trying again. |
| `delete=unconfirmed`, interruption or missing JSON | Check native state and clean up through the approved operator path. Do not assume a failed response means nothing happened. |
| `delete=acknowledged` | Independently verify native cleanup. An SDK acknowledgement can precede physical removal. |

The sandbox TTL is 300 s. The SDK request timeout stays at 60 s as the baseline to leave room for the reported 30 s cold readiness failure (any cold timeout override belongs on a separate client revision). The command timeout is 15 s. HTTP/1.1 is explicit, both retry settings are zero and there is no sleep after create. The first data-plane call probes the input path. This workflow does not measure command-first readiness.

Use [REPORT.md](REPORT.md) to record the build, observed template state and native cleanup. [Local evidence](evidence/README.md) explains exactly what has been tested. The runner emits no raw ID, endpoint, template name, working directory, token, command output or server message. Review artifacts before sharing.
