"""Bounded static scanner for common JavaScript API calls and Spring mappings."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import fnmatch
import os
from pathlib import Path
import re
import stat
from typing import Any
from urllib.parse import urlsplit

from route_matching import analyze_call, normalize_route

SCANNER_VERSION = "3.0"
FRONTEND_EXTS = {".js", ".jsx", ".ts", ".tsx"}
IGNORED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "dist", "build", "target",
    ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".next", ".nuxt", ".gradle", "coverage", "vendor",
}
METHOD_ANNOTATIONS = {
    "GetMapping": "GET",
    "PostMapping": "POST",
    "PutMapping": "PUT",
    "PatchMapping": "PATCH",
    "DeleteMapping": "DELETE",
    "RequestMapping": None,
}
HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}
_CALL_RE = re.compile(
    r"\bfetch\s*\(|\b(?P<client>[A-Za-z_$][\w$]*)\s*\.\s*"
    r"(?P<method>get|post|put|patch|delete)\s*\(",
    re.IGNORECASE,
)
_CLIENT_RE = re.compile(
    r"\b(?:const|let|var)\s+(?P<name>[A-Za-z_$][\w$]*)\s*=\s*"
    r"axios\s*\.\s*create\s*\(",
    re.IGNORECASE,
)
_ANNOTATION_RE = re.compile(
    r"@(?P<name>GetMapping|PostMapping|PutMapping|PatchMapping|"
    r"DeleteMapping|RequestMapping)\b"
)


def _line_number(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _mask_comments(text: str) -> str:
    """Mask JS comments without changing offsets or line numbers."""
    chars = list(text)
    index = 0
    quote: str | None = None
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ("'", '"', "`"):
            quote = char
            index += 1
            continue
        if text.startswith("//", index):
            end = text.find("\n", index)
            if end == -1:
                end = len(text)
            for position in range(index, end):
                chars[position] = " "
            index = end
            continue
        if text.startswith("/*", index):
            end = text.find("*/", index + 2)
            end = len(text) if end == -1 else end + 2
            for position in range(index, end):
                if chars[position] != "\n":
                    chars[position] = " "
            index = end
            continue
        index += 1
    return "".join(chars)


def _balanced_end(text: str, opening: int, left: str, right: str) -> int | None:
    depth = 0
    quote: str | None = None
    index = opening
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ("'", '"', "`"):
            quote = char
        elif char == left:
            depth += 1
        elif char == right:
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _split_top_level(text: str, delimiter: str = ",") -> list[str]:
    result: list[str] = []
    start = 0
    stack: list[str] = []
    quote: str | None = None
    pairs = {")": "(", "]": "[", "}": "{"}
    for index, char in enumerate(text):
        if quote:
            if char == "\\":
                continue
            if char == quote:
                quote = None
            continue
        if char in ("'", '"', "`"):
            quote = char
        elif char in "([{":
            stack.append(char)
        elif char in ")]}":
            if stack and stack[-1] == pairs[char]:
                stack.pop()
        elif char == delimiter and not stack:
            result.append(text[start:index].strip())
            start = index + 1
    result.append(text[start:].strip())
    return result


def _literal_string(expression: str) -> str | None:
    expression = expression.strip()
    if len(expression) >= 2 and expression[0] == expression[-1] and expression[0] in ("'", '"'):
        return expression[1:-1]
    return None


def _collect_constants(sources: dict[str, str]) -> dict[str, str]:
    candidates: dict[str, set[str]] = {}
    declaration = re.compile(
        r"\b(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*"
        r"(['\"])(.*?)\2\s*(?:;|(?=\n|$))",
        re.DOTALL,
    )
    for text in sources.values():
        for match in declaration.finditer(_mask_comments(text)):
            candidates.setdefault(match.group(1), set()).add(match.group(3))
    return {
        name: next(iter(values))
        for name, values in candidates.items()
        if len(values) == 1
    }


def _resolve_route_expression(
    expression: str,
    constants: dict[str, str],
    allow_relative: bool = False,
) -> tuple[str | None, bool]:
    """Resolve literal routes, simple constants, and route-parameter templates."""
    expression = expression.strip()
    literal = _literal_string(expression)
    if literal is not None:
        route = literal
    elif expression.startswith("`") and expression.endswith("`"):
        template = expression[1:-1]
        pieces: list[str] = []
        cursor = 0
        for match in re.finditer(r"\$\{([^{}]+)\}", template):
            pieces.append(template[cursor:match.start()])
            name = match.group(1).strip()
            if name in constants:
                pieces.append(constants[name])
            elif not "".join(pieces):
                return None, True
            elif re.fullmatch(r"[A-Za-z_$][\w$]*", name):
                pieces.append("{" + name + "}")
            else:
                return None, True
            cursor = match.end()
        pieces.append(template[cursor:])
        route = "".join(pieces)
    elif re.fullmatch(r"[A-Za-z_$][\w$]*", expression) and expression in constants:
        route = constants[expression]
    else:
        return None, True

    route = route.strip()
    if not route:
        return "/", False
    if route.startswith(("http://", "https://")):
        route = urlsplit(route).path or "/"
    if not route.startswith("/") and allow_relative:
        return route.strip("/"), False
    if not route.startswith("/"):
        return None, True
    return normalize_route(route), False


def _object_property(expression: str, property_name: str) -> str | None:
    object_text = expression.strip()
    if object_text.startswith("{") and object_text.endswith("}"):
        object_text = object_text[1:-1]
    for property_expression in _split_top_level(object_text):
        match = re.match(
            rf"\s*{re.escape(property_name)}\s*:\s*(.*)\s*$",
            property_expression,
            re.DOTALL,
        )
        if match:
            return match.group(1).strip()
    return None


def _client_bases(sources: dict[str, str], constants: dict[str, str]) -> dict[str, str | None]:
    instances: dict[str, set[str | None]] = {}
    for text in sources.values():
        masked = _mask_comments(text)
        for match in _CLIENT_RE.finditer(masked):
            opening = masked.find("(", match.start())
            end = _balanced_end(masked, opening, "(", ")")
            if end is None:
                continue
            arguments = _split_top_level(text[opening + 1:end])
            options = arguments[0] if arguments else ""
            base_expression = _object_property(options, "baseURL")
            if base_expression is None:
                base = ""
            else:
                base, dynamic = _resolve_route_expression(base_expression, constants)
                base = None if dynamic else base
            instances.setdefault(match.group("name"), set()).add(base)
    return {
        name: next(iter(values)) if len(values) == 1 else None
        for name, values in instances.items()
    }


def _join_base(base: str | None, route: str | None) -> str | None:
    if route is None or base is None:
        return None
    if not base:
        return route
    base_path = urlsplit(base).path if base.startswith(("http://", "https://")) else base
    return normalize_route(base_path.rstrip("/") + "/" + route.lstrip("/"))


def _method_from_fetch_options(options: str | None) -> str:
    if options:
        expression = _object_property(options, "method")
        literal = _literal_string(expression or "")
        if literal and literal.upper() in HTTP_METHODS:
            return literal.upper()
    return "GET"


def _extract_frontend_calls(
    path: Path,
    root: Path,
    text: str | None = None,
    constants: dict[str, str] | None = None,
    clients: dict[str, str | None] | None = None,
) -> list[dict[str, Any]]:
    text = text if text is not None else path.read_text(encoding="utf-8", errors="replace")
    constants = constants or {}
    clients = clients or {}
    masked = _mask_comments(text)
    lines = text.splitlines()
    found: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()

    for match in _CALL_RE.finditer(masked):
        opening = masked.find("(", match.start())
        end = _balanced_end(masked, opening, "(", ")")
        if end is None:
            continue
        arguments = _split_top_level(text[opening + 1:end])
        is_fetch = masked[match.start():].startswith("fetch")
        if is_fetch:
            if not arguments:
                continue
            method = _method_from_fetch_options(arguments[1] if len(arguments) > 1 else None)
            route, dynamic = _resolve_route_expression(arguments[0], constants)
        else:
            client_name = match.group("client")
            method = match.group("method").upper()
            if client_name.lower() != "axios" and client_name not in clients:
                continue
            if not arguments:
                continue
            client_base = clients.get(client_name, "")
            route, dynamic = _resolve_route_expression(
                arguments[0],
                constants,
                allow_relative=client_name.lower() != "axios" and client_base is not None and bool(client_base),
            )
            if client_name.lower() != "axios":
                route = _join_base(client_base, route)
                dynamic = dynamic or client_base is None

        if route and route.startswith(("http://", "https://")):
            route = normalize_route(urlsplit(route).path or "/")
        line = _line_number(text, match.start())
        source_line = lines[line - 1].strip()[:220] if line <= len(lines) else ""
        column = match.start() - text.rfind("\n", 0, match.start())
        key = (method, route, str(path.relative_to(root)), line, column)
        if key in seen:
            continue
        seen.add(key)
        found.append(
            {
                "method": method,
                "route": route,
                "dynamic": dynamic,
                "file": path.relative_to(root).as_posix(),
                "line": line,
                "column": column,
                "source": source_line,
            }
        )
    return found


def _annotation_end(text: str, opening: int) -> int:
    end = _balanced_end(text, opening, "(", ")")
    return len(text) if end is None else end


def _annotation_paths(arguments: str) -> list[str]:
    value_expression: str | None = None
    for part in _split_top_level(arguments):
        named = re.match(r"\s*(?:value|path)\s*=\s*(.*)", part, re.DOTALL)
        if named:
            value_expression = named.group(1)
            break
        if "=" not in part and value_expression is None:
            value_expression = part
    if value_expression is None:
        return [""]
    return re.findall(r'"([^"]*)"|\'([^\']*)\'', value_expression) and [
        a or b for a, b in re.findall(r'"([^"]*)"|\'([^\']*)\'', value_expression)
    ] or []


def _annotation_methods(name: str, arguments: str) -> list[str | None]:
    default = METHOD_ANNOTATIONS[name]
    if default:
        return [default]
    match = re.search(r"\bmethod\s*=\s*(\{[^}]*\}|[A-Za-z0-9_$.]+)", arguments)
    if not match:
        return [None]
    values = re.findall(r"RequestMethod\.(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)", match.group(1))
    return [value for value in values] or [None]


def _extract_java_endpoints(path: Path, root: Path, text: str | None = None) -> list[dict[str, Any]]:
    text = text if text is not None else path.read_text(encoding="utf-8", errors="replace")
    class_match = re.search(r"\bclass\s+[A-Za-z_$][\w$]*", text)
    class_start = class_match.start() if class_match else len(text)
    annotations: list[dict[str, Any]] = []

    for match in _ANNOTATION_RE.finditer(text):
        opening = text.find("(", match.end())
        if opening == -1 or text[match.end():opening].strip():
            arguments = ""
            end = match.end()
        else:
            end = _annotation_end(text, opening)
            arguments = text[opening + 1:end]
        annotations.append(
            {
                "name": match.group("name"),
                "start": match.start(),
                "end": end + (1 if end < len(text) and text[end] == ")" else 0),
                "line": _line_number(text, match.start()),
                "arguments": arguments,
                "paths": _annotation_paths(arguments),
                "methods": _annotation_methods(match.group("name"), arguments),
            }
        )

    class_annotations = [item for item in annotations if item["start"] < class_start]
    method_annotations = [item for item in annotations if item["start"] >= class_start]
    base_paths = [""]
    if class_annotations:
        class_path = next(
            (item for item in reversed(class_annotations) if item["name"] == "RequestMapping"),
            None,
        )
        if class_path:
            base_paths = class_path["paths"] or [""]

    endpoints: list[dict[str, Any]] = []
    for annotation in method_annotations:
        if annotation["name"] == "RequestMapping" and not any(annotation["methods"]):
            methods = [None]
        else:
            methods = annotation["methods"]
        subpaths = annotation["paths"] or [""]
        for base in base_paths:
            for subpath in subpaths:
                route = normalize_route(f"{base.rstrip('/')}/{subpath.lstrip('/')}")
                for method in methods:
                    endpoints.append(
                        {
                            "method": method,
                            "route": route,
                            "file": path.relative_to(root).as_posix(),
                            "line": annotation["line"],
                            "source": text.splitlines()[annotation["line"] - 1].strip()[:220],
                        }
                    )

    if not class_match:
        # A standalone mapping in a test fixture or unusual source remains usable.
        for annotation in class_annotations:
            if annotation["name"] == "RequestMapping" and annotation["methods"] == [None]:
                continue
            for route in annotation["paths"] or [""]:
                for method in annotation["methods"]:
                    endpoints.append(
                        {
                            "method": method,
                            "route": normalize_route(route),
                            "file": path.relative_to(root).as_posix(),
                            "line": annotation["line"],
                            "source": text.splitlines()[annotation["line"] - 1].strip()[:220],
                        }
                    )
    return endpoints


def _load_gitignore(current: Path, rules: list[tuple[str, str, bool]], warnings: list[str]) -> None:
    ignore_file = current / ".gitignore"
    if not ignore_file.is_file() or ignore_file.is_symlink():
        return
    try:
        for line in ignore_file.read_text(encoding="utf-8", errors="replace").splitlines():
            pattern = line.strip()
            if not pattern or pattern.startswith("#"):
                continue
            negated = pattern.startswith("!")
            if negated:
                pattern = pattern[1:]
            rules.append((str(current), pattern, negated))
    except OSError:
        warnings.append("A .gitignore file could not be read.")


def _matches_gitignore(path: Path, root: Path, rules: list[tuple[str, str, bool]]) -> bool:
    ignored = False
    relative = path.relative_to(root).as_posix()
    if any(part in IGNORED_DIRS for part in path.relative_to(root).parts):
        return True

    for base_text, pattern, negated in rules:
        base = Path(base_text)
        try:
            scoped = path.relative_to(base).as_posix()
        except ValueError:
            continue
        directory_only = pattern.endswith("/")
        pattern = pattern.strip("/")
        if not pattern:
            continue
        if "/" in pattern:
            matched = fnmatch.fnmatchcase(scoped, pattern) or scoped.startswith(pattern + "/")
        else:
            matched = any(fnmatch.fnmatchcase(part, pattern) for part in Path(scoped).parts)
        if directory_only and not path.is_dir():
            matched = matched and any(
                fnmatch.fnmatchcase("/".join(Path(scoped).parts[:index]), pattern)
                for index in range(1, len(Path(scoped).parts))
            )
        if matched:
            ignored = not negated
    return ignored


def _read_source(path: Path, max_file_size: int) -> str:
    if path.is_symlink():
        raise OSError("Symbolic links are not scanned.")
    file_stat = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(file_stat.st_mode):
        raise OSError("Not a regular file.")
    if file_stat.st_size > max_file_size:
        raise OverflowError
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        with os.fdopen(descriptor, "r", encoding="utf-8", errors="replace") as source:
            return source.read(max_file_size + 1)
    except OSError:
        raise


def _raise_walk_error(error: OSError) -> None:
    raise error


def scan_repository(
    repo_path: str | os.PathLike[str],
    *,
    max_files: int = 10_000,
    max_file_size: int = 1_000_000,
    max_total_bytes: int = 20_000_000,
) -> dict[str, Any]:
    try:
        root = Path(repo_path).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise ValueError("Repository path cannot be resolved.") from exc
    if not root.exists() or not root.is_dir():
        raise ValueError("Repository folder must be an existing directory.")
    if not os.access(root, os.R_OK | os.X_OK):
        raise ValueError("Repository folder is not readable.")
    if max_files < 1 or max_file_size < 1 or max_total_bytes < 1:
        raise ValueError("Scan resource limits must be positive integers.")

    warnings: list[str] = []
    gitignore_rules: list[tuple[str, str, bool]] = []
    source_paths: list[Path] = []
    discovery_limited = False
    for current_text, dirs, names in os.walk(
        root, topdown=True, followlinks=False, onerror=_raise_walk_error
    ):
        current = Path(current_text)
        _load_gitignore(current, gitignore_rules, warnings)
        dirs[:] = [
            name
            for name in dirs
            if not (current / name).is_symlink()
            and not _matches_gitignore(current / name, root, gitignore_rules)
        ]
        for name in names:
            source_path = current / name
            if source_path.is_symlink() or source_path.suffix.lower() not in FRONTEND_EXTS | {".java"}:
                continue
            try:
                source_path.resolve().relative_to(root)
            except ValueError:
                continue
            if _matches_gitignore(source_path, root, gitignore_rules):
                continue
            source_paths.append(source_path)
            if len(source_paths) > max_files:
                discovery_limited = True
                break
        if discovery_limited:
            break

    if not source_paths:
        raise ValueError("No supported JavaScript, TypeScript, or Java source files were found.")

    source_paths.sort()
    if discovery_limited:
        warnings.append(
            f"File-count limit reached ({max_files}); file discovery was stopped early."
        )
    sources: dict[str, str] = {}
    skipped_file_count = 0
    total_bytes = 0
    files_scanned = 0
    for candidate_index, source_path in enumerate(source_paths):
        if candidate_index >= max_files:
            if not discovery_limited:
                warnings.append(
                    f"File-count limit reached ({max_files}); remaining files were not scanned."
                )
            break
        try:
            size = source_path.stat(follow_symlinks=False).st_size
            if size > max_file_size or total_bytes + size > max_total_bytes:
                skipped_file_count += 1
                warnings.append("One or more files exceeded configured scan size limits.")
                continue
            text = _read_source(source_path, max_file_size)
            if len(text.encode("utf-8", errors="replace")) + total_bytes > max_total_bytes:
                skipped_file_count += 1
                warnings.append("One or more files exceeded configured scan size limits.")
                continue
            sources[source_path.relative_to(root).as_posix()] = text
            total_bytes += len(text.encode("utf-8", errors="replace"))
            files_scanned += 1
        except OverflowError:
            skipped_file_count += 1
            warnings.append("One or more files exceeded configured scan size limits.")
        except OSError:
            skipped_file_count += 1
            warnings.append("One or more supported source files could not be read.")

    constants = _collect_constants(sources)
    clients = _client_bases(sources, constants)
    frontend_calls: list[dict[str, Any]] = []
    backend_endpoints: list[dict[str, Any]] = []
    for relative, text in sources.items():
        source_path = root / relative
        if source_path.suffix.lower() in FRONTEND_EXTS:
            frontend_calls.extend(
                _extract_frontend_calls(source_path, root, text, constants, clients)
            )
        elif source_path.suffix.lower() == ".java":
            backend_endpoints.extend(_extract_java_endpoints(source_path, root, text))

    unique_calls: dict[tuple[Any, ...], dict[str, Any]] = {}
    for call in frontend_calls:
        unique_calls.setdefault(
            (
                call["method"],
                call["route"],
                call["file"],
                call["line"],
                call["column"],
            ),
            call,
        )
    frontend_calls = list(unique_calls.values())

    results = [analyze_call(call, backend_endpoints) for call in frontend_calls]
    counts = Counter(result["status"] for result in results)
    findings = [
        {
            "severity": "Potential mismatch",
            "title": result["reason"],
            "method": result["frontend_method"],
            "route": result["frontend_route"],
            "frontend_file": result["frontend_file"],
            "frontend_line": result["frontend_line"],
            "frontend_source": result["frontend_source"],
            "detail": result["reason"],
        }
        for result in results
        if result["status"] == "Potential mismatch"
    ]

    limitations = [
        "Rule-based static analysis; this is not a complete JavaScript, TypeScript, or Java parser.",
        "Dynamic expressions, imported constants not declared in the scanned repository, and runtime-built URLs may remain unverified.",
        "Spring custom annotations, inherited mappings, gateway rewrites, and application-specific route transformations are not inferred.",
        "A potential mismatch is not proof of a runtime defect; verify each result against application configuration.",
        "The scanner reads source files only and never executes scanned code.",
    ]
    return {
        "scanner_version": SCANNER_VERSION,
        "scan_timestamp": datetime.now(timezone.utc).isoformat(),
        "repository": str(root),
        "repository_label": root.name or "repository",
        "files_scanned_count": files_scanned,
        "source_files_found_count": len(source_paths),
        "skipped_file_count": skipped_file_count,
        "bytes_scanned": total_bytes,
        "resource_limits": {
            "max_files": max_files,
            "max_file_size": max_file_size,
            "max_total_bytes": max_total_bytes,
        },
        "warnings": list(dict.fromkeys(warnings)),
        "frontend_calls_count": len(frontend_calls),
        "backend_endpoints_count": len(backend_endpoints),
        "exact_matches_count": counts["Exact match"],
        "pattern_matches_count": counts["Pattern match"],
        "potential_mismatches_count": counts["Potential mismatch"],
        "unverified_calls_count": counts["Unverified"],
        "findings_count": len(findings),
        "frontend_calls": frontend_calls,
        "backend_endpoints": backend_endpoints,
        "results": results,
        "findings": findings,
        "limitations": limitations,
    }
