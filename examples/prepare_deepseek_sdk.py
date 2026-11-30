"""Prepare one read-only DeepSeek SDK for several Linux task Python versions."""

from argparse import ArgumentParser
from importlib.metadata import distributions
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def pip(*args):
    subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", *map(str, args)], check=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--python-version", action="append", choices=("3.10", "3.11", "3.12", "3.13", "3.14"))
    args = parser.parse_args()
    output = args.output.resolve()
    if sys.platform != "linux" or platform.machine() != "x86_64":
        parser.error("Use an x86-64 Linux Python to prepare the SDK")
    if output.exists():
        parser.error("Choose a new output directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    host_version = f"{sys.version_info.major}.{sys.version_info.minor}"
    source = Path(__file__).resolve().parents[1] / "transharness/native/deepseek/sdk"
    with TemporaryDirectory(prefix=".deepseek-sdk-", dir=output.parent) as directory:
        work = Path(directory)
        installed = work / "sdk"
        pip("install", "--target", installed, "--only-binary=:all:", "pydantic>=2.10,<3")
        core = next(d for d in distributions(path=[str(installed)])
                    if d.metadata["Name"].replace("-", "_") == "pydantic_core")
        for version in set(args.python_version or ()) - {host_version}:
            abi = "cp" + version.replace(".", "")
            wheels = work / abi
            pip("download", "--no-deps", "--only-binary=:all:", "--platform", "manylinux2014_x86_64",
                "--implementation", "cp", "--python-version", version, "--abi", abi, "--dest", wheels,
                f"pydantic-core=={core.version}")
            wheel, = wheels.glob("*.whl")
            with ZipFile(wheel) as archive:
                member, = (name for name in archive.namelist()
                           if name.startswith("pydantic_core/_pydantic_core.") and name.endswith(".so"))
                (installed / "pydantic_core" / Path(member).name).write_bytes(archive.read(member))
        shutil.copytree(source, installed / "deepseek_harness", ignore=shutil.ignore_patterns("__pycache__"))
        installed.rename(output)


if __name__ == "__main__":
    main()
