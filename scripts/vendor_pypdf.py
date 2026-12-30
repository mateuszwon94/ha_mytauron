"""Bundle a pypdf wheel with the integration, isolated from the shared pypdf package."""

import argparse
from pathlib import Path, PurePosixPath
import re
import shutil
from zipfile import ZipFile

TARGET = Path(__file__).parents[1] / "custom_components" / "tauron" / "_vendor" / "pypdf"
SELF_IMPORT = re.compile(r"^(\s*)from pypdf(?:\.([\w.]+))? import\b", re.MULTILINE)
ABSOLUTE_IMPORT = re.compile(r"^\s*(?:from pypdf\b|import pypdf\b)", re.MULTILINE)


def relative_imports(source: str, module: PurePosixPath) -> str:
    """Rewrite absolute self-imports so the copy never loads another pypdf version."""
    dots = "." * (len(module.parts) - 1)
    result = SELF_IMPORT.sub(lambda match: f"{match[1]}from {dots}{match[2] or ''} import", source)
    if ABSOLUTE_IMPORT.search(result):
        raise ValueError(f"Unsupported pypdf import in {module}")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path, help="pypdf wheel downloaded with 'pip download --no-deps'")
    wheel = parser.parse_args().wheel

    files = {}
    with ZipFile(wheel) as archive:
        for name in archive.namelist():
            path = PurePosixPath(name)
            if path.parts[0] == "pypdf" and path.suffix == ".py":
                source = archive.read(name).decode("utf-8")
                files[PurePosixPath(*path.parts[1:])] = relative_imports(source, path)
            elif path.name == "LICENSE" and path.parts[0].endswith(".dist-info"):
                files[PurePosixPath("LICENSE")] = archive.read(name).decode("utf-8")
    if PurePosixPath("__init__.py") not in files or PurePosixPath("LICENSE") not in files:
        raise ValueError("The wheel does not contain pypdf and its license")

    shutil.rmtree(TARGET, ignore_errors=True)
    for path, source in files.items():
        destination = TARGET / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(source, encoding="utf-8", newline="\n")
    (TARGET.parent / "__init__.py").write_text('"""Third-party packages bundled with the integration."""\n',
                                               encoding="utf-8", newline="\n")
    print(f"Bundled {len(files)} files from {wheel.name}")


if __name__ == "__main__":
    main()
