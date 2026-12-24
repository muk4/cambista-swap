import shutil
import subprocess
import time
import uuid
from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence

READY_TIMEOUT_SECONDS = 60
LIFETIME_SECONDS = 3600


def docker_command(*arguments: str) -> list[str]:
    executable = shutil.which("docker")

    if executable is None:
        pytest.fail("Docker is required for these tests, but the docker command was not found.", pytrace=False)

    return [executable, *arguments]


def run_docker(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(docker_command(*arguments), capture_output=True, text=True, check=False)  # noqa: S603 - fixed arguments, no outside input


def docker(*arguments: str) -> str:
    result = run_docker(*arguments)

    if result.returncode != 0:
        pytest.fail(f"Docker is required for these tests, but `docker {arguments[0]}` failed: {result.stderr.strip()}", pytrace=False)

    return result.stdout.strip()


def wait_until(what: str, is_done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS

    while not is_done():
        if time.monotonic() > deadline:
            pytest.fail(f"{what} in Docker was not ready after {READY_TIMEOUT_SECONDS} seconds.", pytrace=False)

        time.sleep(0.1)


@contextmanager
def container(image: str, command: str, port: int, options: Sequence[str] = ()) -> Generator[tuple[str, str]]:
    docker("info", "--format", "{{.ServerVersion}}")
    name = f"cambista-test-{uuid.uuid4().hex[:12]}"
    ends_with_these_tests = ["-s", "KILL", str(LIFETIME_SECONDS), "sh", "-c", f"{command} & cat > /dev/null"]
    run = ["run", "--interactive", "--rm", "--name", name, "--publish", f"127.0.0.1::{port}", *options]
    started = docker_command(*run, "--entrypoint", "timeout", image, *ends_with_these_tests)

    with subprocess.Popen(started, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as process:  # noqa: S603 - fixed arguments, no outside input
        try:
            wait_until(image, lambda: process.poll() is not None or run_docker("port", name, f"{port}/tcp").returncode == 0)

            yield name, docker("port", name, f"{port}/tcp").splitlines()[0]
        finally:
            run_docker("rm", "--force", "--volumes", name)
