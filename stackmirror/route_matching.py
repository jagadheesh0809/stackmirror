"""Centralized route normalization and conservative frontend/backend matching."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit


_VARIABLE_SEGMENT = re.compile(r"^(?:\{[^{}]+\}|:[A-Za-z_$][\w$]*)$")


def normalize_route(route: str) -> str:
    """Normalize separators while preserving path segments and route variables."""
    route = route.strip().strip("\"'")
    if route.startswith(("http://", "https://")):
        route = urlsplit(route).path or "/"
    route = route.split("?", 1)[0].split("#", 1)[0]
    route = re.sub(r"/+", "/", route)
    if not route.startswith("/"):
        route = "/" + route
    return route.rstrip("/") or "/"


def _segments(route: str) -> list[str]:
    normalized = normalize_route(route)
    return [] if normalized == "/" else normalized.strip("/").split("/")


def routes_compatible(frontend_route: str, backend_route: str) -> bool:
    """Return whether equal-length paths can match using route variables."""
    frontend = _segments(frontend_route)
    backend = _segments(backend_route)
    if len(frontend) != len(backend):
        return False
    for front_segment, back_segment in zip(frontend, backend):
        front_variable = bool(_VARIABLE_SEGMENT.fullmatch(front_segment))
        back_variable = bool(_VARIABLE_SEGMENT.fullmatch(back_segment))
        if not front_variable and not back_variable and front_segment != back_segment:
            return False
    return True


def _unknown_prefix_candidate(
    frontend_route: str,
    backend_endpoints: list[dict[str, Any]],
    method: str,
) -> dict[str, Any] | None:
    """Find a conventional API/gateway prefix candidate without matching it."""
    segments = _segments(frontend_route)
    if len(segments) < 2:
        return None
    first = segments[0].lower()
    if first in {"api", "gateway", "proxy", "edge"} or "gateway" in first:
        offsets = [1]
        if first == "api" and len(segments) > 2 and re.fullmatch(r"v\d+", segments[1], re.I):
            offsets.append(2)
        if first in {"gateway", "proxy", "edge"} and len(segments) > 2 and segments[1].lower() == "api":
            offsets.append(2)
            if len(segments) > 3 and re.fullmatch(r"v\d+", segments[2], re.I):
                offsets.append(3)
    elif re.fullmatch(r"api(?:-v?\d+|v\d+)", first):
        offsets = [1]
    else:
        return None
    for offset in offsets:
        suffix = "/" + "/".join(segments[offset:])
        for endpoint in backend_endpoints:
            if endpoint.get("method") == method and normalize_route(endpoint["route"]) == suffix:
                return endpoint
    return None


def _endpoint_fields(endpoint: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "backend_method": endpoint.get("method") if endpoint else None,
        "backend_route": endpoint.get("route") if endpoint else None,
        "backend_file": endpoint.get("file") if endpoint else None,
        "backend_line": endpoint.get("line") if endpoint else None,
        "backend_source": endpoint.get("source") if endpoint else None,
    }


def analyze_call(
    call: dict[str, Any],
    backend_endpoints: list[dict[str, Any]],
) -> dict[str, Any]:
    method = call.get("method")
    route = call.get("route")
    candidate: dict[str, Any] | None = None

    if not route or call.get("dynamic"):
        status = "Unverified"
        reason = "The frontend URL could not be resolved statically."
    else:
        route = normalize_route(route)
        same_route = [
            endpoint
            for endpoint in backend_endpoints
            if routes_compatible(route, endpoint["route"])
        ]
        exact = next(
            (
                endpoint for endpoint in same_route
                if endpoint.get("method") == method
                and normalize_route(endpoint["route"]) == route
            ),
            None,
        )
        patterned = next(
            (
                endpoint for endpoint in same_route
                if endpoint.get("method") == method
            ),
            None,
        )
        unknown_method = next(
            (endpoint for endpoint in same_route if endpoint.get("method") is None),
            None,
        )
        wrong_method = next(
            (endpoint for endpoint in same_route if endpoint.get("method") is not None),
            None,
        )

        if exact:
            status, candidate = "Exact match", exact
            reason = "The HTTP method and normalized route match exactly."
        elif patterned:
            status, candidate = "Pattern match", patterned
            reason = "The HTTP method matches and route variables or concrete path segments are compatible."
        elif unknown_method:
            status, candidate = "Unverified", unknown_method
            reason = "A compatible backend route was found, but its HTTP method is not statically known."
        elif wrong_method:
            status, candidate = "Potential mismatch", wrong_method
            reason = (
                f"A compatible backend route was found, but its HTTP method is "
                f"{wrong_method['method']} instead of {method}."
            )
        else:
            prefix_candidate = _unknown_prefix_candidate(route, backend_endpoints, method)
            if prefix_candidate:
                status, candidate = "Unverified", prefix_candidate
                reason = (
                    "The backend route matches after a possible /api prefix, but "
                    "the scanner cannot determine whether a gateway rewrites that prefix."
                )
            else:
                status = "Potential mismatch"
                reason = (
                    f"No backend endpoint matched {method} {route}. This is a "
                    "static-analysis result, not a confirmed runtime defect."
                )

    return {
        "status": status,
        "match_type": status.lower(),
        "reason": reason,
        "message": reason,
        "frontend_method": method,
        "frontend_route": route,
        "frontend_file": call.get("file"),
        "frontend_line": call.get("line"),
        "frontend_column": call.get("column"),
        "frontend_source": call.get("source"),
        "expected_route": route,
        "detected_route": candidate.get("route") if candidate else None,
        **_endpoint_fields(candidate),
    }
