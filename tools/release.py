"""Check the explicit distribution list. No credentials or git metadata needed."""

import argparse
import hashlib
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "tools/public-files.txt"
ARCHIVE = ROOT / ".local" / "AutoLink-V2-0.5.4-voice.zip"
SECRET = re.compile(
    r"sk-[A-Za-z0-9_-]{18,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
    r"|(?:LLM_API_KEY|AMAP_API_KEY)\s*=\s*['\"]?[a-zA-Z0-9_-]{16,}"
    r"|[?&]key=[0-9a-fA-F]{32}|gh[pousr]_[A-Za-z0-9_]{30,}"
    r"|[A-Za-z]:[\\/]Users[\\/]|[A-Za-z]:[\\/]BTD[\\/]"
)


def public_files():
    names = (ROOT / MANIFEST).read_text(encoding="utf8").splitlines()
    allowed = {"autolink", "tests", "web", "docs", "tools", ".github"}
    if MANIFEST not in names or len(set(names)) != len(names):
        raise ValueError("invalid release list")
    files = {}
    for name in names:
        path = ROOT / name
        parts = Path(name).parts
        if (
            not path.resolve().is_relative_to(ROOT)
            or ".." in parts
            or path.is_symlink()
            or (len(parts) > 1 and parts[0] not in allowed)
            or any(p.startswith(".env") and p != ".env.example" for p in parts)
            or path.suffix in {".db", ".sqlite", ".pem", ".sent", ".key", ".zip"}
        ):
            raise ValueError(f"forbidden path {name}")
        data = path.read_bytes()
        if path.suffix != ".png":
            body = data.decode("utf8")
            if SECRET.search(body):
                raise ValueError(f"check secrets or machine paths in {name}")
            if name == ".env.example" and re.search(
                r"(?m)^(LLM|AMAP)_API_KEY=.+", body.replace("\r", "")
            ):
                raise ValueError("example credentials must be empty")
        files[name] = data
    for name, data in files.items():
        if name.endswith(".md"):
            for link in re.findall(r"\]\(([^)\s]+)\)", data.decode()):
                if link.startswith(("https://", "http://", "#")):
                    continue
                target = (ROOT / name).parent / link.split("#")[0]
                if target.resolve().relative_to(ROOT).as_posix() not in files:
                    raise ValueError(f"broken release link {name} -> {link}")
    return files


def main():
    parser = argparse.ArgumentParser()
    flags = parser.add_mutually_exclusive_group()
    flags.add_argument("--pack", action="store_true")
    flags.add_argument("--check-zip", action="store_true")
    args = parser.parse_args()
    files = public_files()
    if args.pack:
        ARCHIVE.parent.mkdir(exist_ok=True)
        with zipfile.ZipFile(ARCHIVE, "w") as archive:
            for name, data in sorted(files.items()):
                archive.writestr(
                    zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED
                )
    if args.check_zip or args.pack:
        with zipfile.ZipFile(ARCHIVE) as archive:
            if sorted(archive.namelist()) != sorted(files) or any(
                archive.read(k) != v for k, v in files.items()
            ):
                raise ValueError("distribution differs from manifest")
        print("SHA256", hashlib.sha256(ARCHIVE.read_bytes()).hexdigest())
    print(len(files), "files checked")


if __name__ == "__main__":
    main()
