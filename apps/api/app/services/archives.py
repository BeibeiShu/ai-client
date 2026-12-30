"""Read bounded ZIP text members without materializing their paths on disk."""

import re
import stat
import struct
import unicodedata
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from app.core.config import Settings
from app.services.documents import TEXT_FORMATS

ZIP_MIME = "application/zip"
ZIP_MIMES = {ZIP_MIME, "application/x-zip", "application/x-zip-compressed", "application/octet-stream", ""}
MAX_PATH_LENGTH = 512
MAX_COMPRESSION_RATIO = 1000
END_RECORD = struct.Struct("<4s4H2LH")
CENTRAL_RECORD = struct.Struct("<4s24x3H12x")

IGNORED_DIRECTORIES = {
    ".angular", ".cache", ".git", ".gradle", ".hg", ".idea", ".mypy_cache", ".next", ".nuxt",
    ".pytest_cache", ".ruff_cache", ".svelte-kit", ".svn", ".tox", ".turbo", ".venv", ".yarn",
    "__macosx", "__pycache__", "bin", "build", "coverage", "dist", "node_modules", "obj",
    "site-packages", "target", "vendor", "venv",
}
SENSITIVE_DIRECTORIES = {".aws", ".azure", ".config", ".docker", ".gnupg", ".kube", ".ssh", "secrets"}
SENSITIVE_FILENAMES = {
    ".bash_history", ".dockerconfigjson", ".git-credentials", ".netrc", ".npmrc", ".pypirc", ".yarnrc",
    ".zsh_history", "credentials", "id_dsa", "id_ecdsa", "id_ed25519", "id_rsa", "known_hosts",
    "service-account.json", "terraform.tfstate", "terraform.tfstate.backup",
}
SENSITIVE_SUFFIXES = {".cer", ".crt", ".der", ".jks", ".key", ".keystore", ".p12", ".pem", ".pfx", ".tfstate"}
TEXT_FILENAMES = {
    ".dockerignore", ".editorconfig", ".gitattributes", ".gitignore", "authors", "changelog", "cmakelists.txt",
    "containerfile", "contributing", "dockerfile", "gemfile", "jenkinsfile", "license", "makefile", "notice",
    "procfile", "readme", "rakefile",
}
TEXT_EXTENSIONS = TEXT_FORMATS | {
    "adoc", "asm", "bash", "bat", "cjs", "cmake", "conf", "config", "cpp", "csproj", "dart", "diff",
    "ex", "exs", "fish", "fs", "gql", "gradle", "graphql", "hpp", "ini", "ipynb", "jinja", "jinja2",
    "jsonc", "kt", "kts", "less", "log", "lua", "markdown", "mjs", "patch", "pl", "properties", "proto",
    "ps1", "r", "rst", "sass", "scala", "scss", "svelte", "swift", "tf", "vue", "zig", "zsh",
}
BINARY_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
PRIVATE_KEY = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")


class UnsafeArchive(ValueError):
    pass


@dataclass(frozen=True)
class ArchiveMember:
    path: str
    size_bytes: int
    text: str


def _validate_directory(data: bytes, limit: int) -> None:
    # Bound the actual central directory count before zipfile allocates its entry objects.
    end = data.rfind(b"PK\x05\x06", max(0, len(data) - 65_535 - END_RECORD.size))
    if end < 0 or len(data) - end < END_RECORD.size:
        raise BadZipFile("Missing ZIP end record.")
    _, disk, directory_disk, disk_entries, entries, size, _, comment_size = END_RECORD.unpack_from(data, end)
    if disk or directory_disk or disk_entries != entries or entries > limit:
        raise UnsafeArchive("The archive is split across disks or contains too many entries.")
    position = end - size
    if position < 0 or end + END_RECORD.size + comment_size != len(data):
        raise BadZipFile("Invalid ZIP directory size.")
    for _ in range(entries):
        if position + CENTRAL_RECORD.size > end:
            raise BadZipFile("Truncated ZIP directory.")
        signature, name_size, extra_size, entry_comment_size = CENTRAL_RECORD.unpack_from(data, position)
        if signature != b"PK\x01\x02":
            raise BadZipFile("Invalid ZIP directory entry.")
        position += CENTRAL_RECORD.size + name_size + extra_size + entry_comment_size
    if position != end:
        raise BadZipFile("Inconsistent ZIP directory entries.")


def _member_path(entry: ZipInfo, is_directory: bool) -> str:
    path = entry.orig_filename.replace("\\", "/")
    if is_directory:
        path = path.removesuffix("/")
    if (
        len(path) > MAX_PATH_LENGTH
        or any(part in {"", ".", ".."} for part in path.split("/"))
        or ":" in path
        or any(unicodedata.category(char).startswith("C") or char in "\u2028\u2029" for char in path)
    ):
        raise UnsafeArchive("The archive contains an unsafe entry path.")
    return path


def _is_text_path(path: str) -> bool:
    parts = path.lower().split("/")
    name = parts[-1]
    suffix = PurePosixPath(name).suffix
    if (
        set(parts[:-1]) & (IGNORED_DIRECTORIES | SENSITIVE_DIRECTORIES)
        or name in SENSITIVE_FILENAMES
        or name.startswith((".env", "credentials.", "secrets.", "secret.", "service-account.", "id_rsa."))
        or suffix in SENSITIVE_SUFFIXES
        or name.endswith((".min.js", ".min.css", ".generated.ts", ".generated.js", ".lock"))
        or name in {"package-lock.json", "pnpm-lock.yaml", "npm-shrinkwrap.json"}
    ):
        return False
    return name in TEXT_FILENAMES or suffix[1:] in TEXT_EXTENSIONS


def iter_members(data: bytes, settings: Settings) -> Iterator[ArchiveMember | None]:
    _validate_directory(data, settings.zip_max_entries)
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        if sum(entry.file_size for entry in entries) > settings.zip_max_uncompressed_bytes:
            raise UnsafeArchive("The archive exceeds the uncompressed size limit.")

        seen: set[str] = set()
        file_paths: set[str] = set()
        paths = []
        for entry in entries:
            mode = stat.S_IFMT(entry.external_attr >> 16)
            directory = entry.orig_filename.endswith(("/", "\\")) or mode == stat.S_IFDIR
            path = _member_path(entry, directory)
            canonical = unicodedata.normalize("NFC", path).casefold()
            if canonical in seen:
                raise UnsafeArchive("The archive contains duplicate entry paths.")
            if mode not in {0, stat.S_IFREG, stat.S_IFDIR} or entry.external_attr & 0x400:
                raise UnsafeArchive("The archive contains a link or special entry.")
            if entry.flag_bits & 1:
                raise UnsafeArchive("Encrypted archive entries are unsupported.")
            seen.add(canonical)
            if not directory:
                file_paths.add(canonical)
            paths.append((entry, path, canonical, directory))

        for entry, path, canonical, directory in paths:
            if any(str(parent) in file_paths for parent in PurePosixPath(canonical).parents):
                raise UnsafeArchive("The archive contains conflicting entry paths.")
            if directory:
                continue
            if not _is_text_path(path):
                yield None
                continue
            if entry.file_size > settings.zip_max_member_bytes:
                raise UnsafeArchive("An archive entry exceeds the file size limit.")
            if entry.file_size > max(65_536, entry.compress_size * MAX_COMPRESSION_RATIO):
                raise UnsafeArchive("An archive entry exceeds the compression ratio limit.")
            if entry.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
                raise UnsafeArchive("The archive uses an unsupported compression method.")
            try:
                with archive.open(entry) as stream:
                    body = stream.read(settings.zip_max_member_bytes + 1)
            except (EOFError, RuntimeError, ValueError, zlib.error) as error:
                raise BadZipFile("Invalid ZIP entry data.") from error
            if len(body) != entry.file_size:
                raise BadZipFile("Inconsistent ZIP entry size.")
            try:
                content = body.decode("utf-8-sig")
            except UnicodeDecodeError:
                yield None
                continue
            if BINARY_CONTROL.search(content) or PRIVATE_KEY.search(content):
                yield None
                continue
            yield ArchiveMember(path, entry.file_size, content)
