# T6 operator report

Use one copy per trial. Replace each bracketed field. Keep identifiers, credentials, internal hosts, headers and raw logs private.

- Trial date and UTC start [from the client JSON]
- Platform [Linux/amd64, Kubernetes, Fast Sandbox runtime and evidence for KVM]
- Revisions [shim commit, server commit, guest image digest, envd version]
- Template [public alias if shareable, revision, default user, configured `T6_WORKDIR` (e.g., `/home/ubuntu` or default `/home/user`), and restore recipe]
- State [warm or cold, how it was established and verified before the run]
- Entry points [fixed router, adapter prefix, TLS or loopback tunnel]
- Client [client commit SHA, Python, e2b, langchain-e2b and deepagents from the JSON]
- Budgets & timings [readiness budget, SDK `request_timeout`, requested sandbox lifetime, elapsed create time, remaining sandbox lifetime at return, and phase timings in ms]
- Outcome [exit code, result, validated summary or first failed step]
- SDK delete [acknowledged, unconfirmed or no handle]
- Native cleanup [confirmed, pending or unknown, observation method and elapsed time]
- Deviations [timeouts, retries outside the client, infrastructure changes or missing evidence]

Attach reviewed JSON if appropriate. Match `id_sha256_16` privately against the first 16 lowercase hex characters of SHA-256 over the UTF-8 SDK sandbox ID without a newline. With no handle, use the UTC start and the operator's own request logs. A missing response can leave a live sandbox.

## Expected request order

The local recorder saw the following client sequence. Only report a live request count if it was observed independently.

| # | Method and route | Expected operation |
| --- | --- | --- |
| 1 | `POST /compat/e2b/v2/sandboxes` | Create one fresh sandbox |
| 2 | `POST /filesystem.Filesystem/Stat` | Input absent |
| 3 | `POST /files` | Upload `orders.csv` |
| 4 | `POST /process.Process/Start` | Run the report in configured `T6_WORKDIR` (default `/home/user`) |
| 5 | `POST /filesystem.Filesystem/Stat` | Output present |
| 6 | `GET /files` | Read `summary.csv` |
| 7 | `DELETE /compat/e2b/sandboxes/{id}` | Request cleanup |

This is a single framework workflow under [OSEP-0027](https://github.com/opensandbox-group/OpenSandbox/blob/main/oseps/0027-optional-e2b-compatibility.md). Selection, readiness, isolation, concurrent creation and broader compatibility are separate decisions.
