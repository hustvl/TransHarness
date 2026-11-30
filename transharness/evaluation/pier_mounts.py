"""Keep Pier's trial logs available when mounting a native runtime."""
from inspect import signature


def ensure_trial_logs(mounts):
    from pier.environments.docker.docker import DockerEnvironment

    if "mounts_override" in signature(DockerEnvironment).parameters:
        return
    # Older Docker adapters replace the default binds when explicit mounts are present.
    # Compose expands the runner's values separately for each trial.
    targets = {row["target"] for row in mounts}
    for name in ("agent", "verifier", "artifacts"):
        target = f"/logs/{name}"
        if target in targets:
            continue
        source = "${HOST_ARTIFACTS_PATH}" if name == "artifacts" else "${HOST_" + name.upper() + "_LOGS_PATH}"
        mounts.append({"type": "bind", "source": source, "target": target})
