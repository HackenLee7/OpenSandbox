# Local validation · 2026-12-28 UTC

The attached [JSON](fixture.json) comes from `python orders.py --run fixture`. The [selected guest log](linux.log) includes the hashes of the exact client files and test binaries. The client ran inside a network-disabled Docker container in a diskless Linux/amd64 VM emulated with QEMU TCG. The VM had only loopback. The container had no host mounts or published ports.

| Layer | Evidence |
| --- | --- |
| Framework | CPython 3.12.16, `langchain-e2b==0.0.7`, `deepagents==0.7.49` and stock `e2b==2.62.1` |
| Shim | Community [devstack at 91c7b25c3](https://github.com/hpliStartAgain/OpenSandbox/tree/91c7b25c344f1cf4f8f346437a393eb81854746c/components/e2b-shim) with `--real-envd`, real adapter and router, simulated native allocation |
| Guest service | Real [envd 0.8.0](https://github.com/e2b-dev/runtime/tree/f32ee8a2a50052f32e3632ceb451111a98dd5104/packages/envd) with `-isnotfc -no-cgroups` inside the isolated fixture |
| Workflow | UTF-8 upload, command exit 0, exact CSV match for 2 paid orders and 1,275 cents, SDK delete acknowledged |
| Recorder | A separate HTTP fixture checked the seven expected client requests, HTTP/1.1, authentication separation, paths, command deadline and failure handling. Its responses are synthetic. |

The client timings are local diagnostics. Native allocation, restore, KVM, TLS routing, native cleanup and Fast Sandbox performance still require operator evidence. No hosted E2B endpoint or model was used. The zip contains client source and checks only. It does not deploy the shim or include test binaries.

The first direct CLI attempt under software emulation exceeded the lab wrapper's 115-second limit. The successful rerun populated Python's bytecode cache before starting the short-lived devstack. The SDK timeout and retry settings stayed unchanged. The client starts timing immediately before create.

## Follow-up revision note

`fixture.json` and `linux.log` above were recorded on the initial baseline commit `647304da6` (fixed `/home/user` working directory). The subsequent `T6_WORKDIR` revision keeps `/home/user` as the default, keeps the `60 s` SDK `request_timeout` baseline unchanged, adds optional absolute-path `T6_WORKDIR` support (e.g., `/home/ubuntu` for the reference envd-only template), and was re-verified with the offline loopback unit test suite (`test_orders.py`). It has not been re-run inside a new Linux/envd container or on KVM Fast Sandbox.
