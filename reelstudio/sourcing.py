"""Offline validation and authorized local import for Phase 03 sourcing."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date
import hashlib
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from urllib.parse import parse_qsl, unquote, urlsplit

from .jobs import (JOB_ID, JobError, atomic_bytes, digest, ensure_directory, is_digest,
                   job_lock, json_bytes, load_json, load_state, record_step, safe_child, save_state,
                   sync_directory)
from .media import MAX_CLIP_BYTES, probe_media

VERSION = "sourcing/1"
DEFAULT_LIMITS = {"topics": 3, "search_queries": 12, "candidate_clips": 10}
VIDEO_TYPES = {".mp4", ".m4v", ".mov", ".webm", ".mkv"}
LICENSES = {
    "CC0-1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    **{f"CC-{kind.upper()}-{version}": f"https://creativecommons.org/licenses/{kind}/{version}/"
       for kind in ("by", "by-sa") for version in ("3.0", "4.0")},
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise JobError(message)


def string(value: object, field: str) -> str:
    require(isinstance(value, str) and bool(value.strip()) and len(value) <= 4000,
            f"Missing or invalid {field} text")
    return value


def rows(value: object, field: str, maximum: int, *, empty: bool = False) -> list:
    require(isinstance(value, list) and (empty or bool(value)) and len(value) <= maximum,
            f"Invalid {field} list or exceeds the limit of {maximum}")
    return value


def identifier(value: object, field: str) -> str:
    require(isinstance(value, str) and JOB_ID.fullmatch(value) is not None,
            f"Invalid {field} ID")
    return value


def index(value: object, field: str, maximum: int, *, empty: bool = False) -> dict:
    result = {}
    for item in rows(value, field, maximum, empty=empty):
        require(isinstance(item, dict), f"Invalid {field} entry")
        key = identifier(item.get("id"), field)
        require(key not in result, f"Duplicate {field} ID: {key}")
        result[key] = item
    return result


def web_url(value: object, field: str) -> str:
    url = string(value, field)
    require(not any(char.isspace() or ord(char) < 32 or char == "\\" for char in url),
            f"Invalid {field} URL")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError as exc:
        raise JobError(f"Invalid {field} URL") from exc
    # Evidence URLs are stored as metadata and never resolved or fetched by the CLI.
    require(parts.scheme in ("http", "https") and not parts.username and "@" not in parts.netloc
            and port in (None, 80, 443) and "." in host and not host.endswith(".")
            and not host.endswith((".localhost", ".local", ".internal", ".home.arpa"))
            and re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z0-9-]+", host) is not None
            and any(char.isalpha() for char in host.rsplit(".", 1)[-1]), f"Invalid public {field} URL")
    return url


def day(value: object, field: str) -> date:
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
        return parsed
    except (ValueError, TypeError) as exc:
        raise JobError(f"Invalid {field} date (expected YYYY-MM-DD)") from exc


def schema(payload: dict) -> None:
    require(type(payload.get("schema_version")) is int and payload["schema_version"] == 1,
            "Unsupported sourcing schema version")
    require(payload.get("provenance") in ("real", "fixture"), "Invalid sourcing provenance")


def sourcing_limits(path: Path | None = None) -> dict:
    if path is None:
        return DEFAULT_LIMITS.copy()
    limits = load_json(path).get("limits")
    require(isinstance(limits, dict), "Missing production limits")
    for key, ceiling in DEFAULT_LIMITS.items():
        value = limits.get(key)
        require(type(value) is int and 1 <= value <= ceiling,
                f"Invalid production limit {key}; expected 1 through {ceiling}")
    return {key: limits[key] for key in DEFAULT_LIMITS}


def validate_research(payload: dict, limits: dict) -> None:
    schema(payload)
    chosen = identifier(payload.get("topic_id"), "topic")
    topics = index(payload.get("topics"), "topic candidates", limits["topics"])
    require(chosen in topics, "Selected topic is missing from candidates")
    for key, topic in topics.items():
        string(topic.get("title"), "topic title")
        string(topic.get("native_name"), "native name")
        if key != chosen:
            string(topic.get("rejection_reason"), "topic rejection reason")
    used = set()
    for entry in rows(payload.get("queries"), "search queries", limits["search_queries"]):
        require(isinstance(entry, dict), "Invalid query entry")
        language = string(entry.get("language"), "query language")
        require(re.fullmatch(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", language) is not None,
                "Invalid query language tag")
        topic = identifier(entry.get("topic_id"), "query topic")
        require(topic in topics, "Unknown query topic")
        terms = string(entry.get("text"), "query")
        require((topic, language, terms) not in used, "Duplicate search query")
        used.add((topic, language, terms))
    selected = [(language, terms) for topic, language, terms in used if topic == chosen]
    require(len({language.split("-")[0] for language, _ in selected}) >= 2
            and any(topics[chosen]["native_name"].casefold() in terms.casefold() for _, terms in selected),
            "Selected topic needs multilingual queries including its native name")

    sources = index(payload.get("sources"), "sources", 100)
    urls = set()
    for source in sources.values():
        url = web_url(source.get("url"), "source")
        require(url not in urls, "Duplicate source URL")
        urls.add(url)
        for name in ("title", "publisher"):
            string(source.get(name), f"source {name}")
        require(source.get("kind") in ("primary", "authoritative", "corroboration"),
                "Invalid source kind")
        accessed = day(source.get("retrieved_at"), "source access")
        if source.get("date") is not None:
            require(day(source["date"], "source publication") <= accessed,
                    "Source publication follows its access date")

    for claim in index(payload.get("claims"), "claims", 100).values():
        string(claim.get("text"), "claim")
        string(claim.get("uncertainty"), "claim uncertainty")
        require(claim.get("status") == "verified", f"Unsupported or contradicted claim: {claim['id']}")
        support = set()
        for evidence in rows(claim.get("evidence"), "claim evidence", 20):
            require(isinstance(evidence, dict), "Invalid claim evidence entry")
            source_id = identifier(evidence.get("source_id"), "evidence source")
            require(source_id in sources and source_id not in support, "Unknown or duplicate evidence source")
            require(evidence.get("relation") == "supports", f"Unresolved evidence for claim: {claim['id']}")
            string(evidence.get("passage"), "supporting passage paraphrase")
            support.add(source_id)
        require(any(sources[key]["kind"] in ("primary", "authoritative") for key in support),
                f"Claim {claim['id']} requires primary or authoritative evidence")


@dataclass(frozen=True)
class FootageProvider:
    """Discovery accepts reviewed metadata only. Acquisition accepts a permitted local file."""

    acquisition: str
    private: bool = False
    source_host: str | None = None

    def discover(self, candidate: dict) -> None:
        source = candidate.get("source_url")
        if source is None and self.private:
            string(candidate.get("source_record"), "private source record")
        else:
            url = web_url(source, "footage source")
            require(self.source_host is None or urlsplit(url).hostname == self.source_host,
                    "Footage source does not match its provider")

    def local_path(self, base: Path, asset: dict) -> Path:
        require(asset.get("acquisition") == self.acquisition, "Unapproved footage acquisition method")
        path = safe_child(base, string(asset.get("local_file"), "local footage file"))
        require(path.suffix.lower() in VIDEO_TYPES, "Unsupported local footage format")
        return path


PROVIDERS = {
    "wikimedia_commons": FootageProvider("manual_authorized", source_host="commons.wikimedia.org"),
    "open_collection": FootageProvider("manual_authorized"),
    "creator_permission": FootageProvider("creator_delivery", private=True),
    "user_supplied": FootageProvider("user_supplied", private=True),
}


def candidates_for(payload: dict, limits: dict) -> dict:
    schema(payload)
    candidates = index(payload.get("candidates"), "clip candidates", limits["candidate_clips"])
    for candidate in candidates.values():
        provider = candidate.get("provider")
        require(isinstance(provider, str) and provider in PROVIDERS, "Unknown footage provider")
        string(candidate.get("title"), "footage title")
        day(candidate.get("retrieved_at"), "footage access")
        PROVIDERS[provider].discover(candidate)
        require(candidate.get("status") in ("candidate", "rejected"), "Invalid footage candidate status")
        if candidate["status"] == "rejected":
            string(candidate.get("rejection_reason"), "clip rejection reason")
    require(len({candidate_key(item) for item in candidates.values()}) == len(candidates),
            "Duplicate footage candidate source")
    return candidates


def page_key(url: str) -> tuple:
    parts = urlsplit(url)
    query = tuple(sorted((key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                         if not key.lower().startswith("utm_") and key.lower() not in ("fbclid", "gclid")))
    return parts.hostname, unquote(parts.path).rstrip("/"), query


def candidate_key(candidate: dict) -> tuple:
    if candidate.get("source_url") is not None:
        return page_key(candidate["source_url"])
    return (candidate["provider"], candidate["source_record"])


def merge_candidates(previous: dict, incoming: dict, *, review: bool = False) -> dict:
    merged = previous.copy()
    keys = {candidate_key(item): key for key, item in merged.items()}
    for key, item in incoming.items():
        source = candidate_key(item)
        require(keys.get(source, key) == key and (key not in merged or candidate_key(merged[key]) == source),
                "Candidate ID or source conflicts with a previous record")
        old = merged.get(key)
        require(not old or item["provider"] == old["provider"], "Candidate provider conflicts with a previous record")
        if old and old["status"] != item["status"]:
            require(review, f"Candidate {key} has a different recorded status; update it in discover-footage")
        if old and old["status"] == "rejected" and item["status"] == "candidate":
            resolution = item.get("resolution")
            require(isinstance(resolution, dict), f"Missing reviewed resolution for candidate {key}")
            string(resolution.get("evidence"), "rejection resolution evidence")
            require(day(resolution.get("reviewed_at"), "resolution review") >= day(old["retrieved_at"], "footage access"),
                    "Candidate resolution predates its rejection")
        keys[source] = key
        merged[key] = {**old, **item} if old else item
    return merged


def rights(asset: dict, candidate: dict, provider: FootageProvider) -> None:
    for field in ("author", "attribution"):
        string(asset.get(field), field)
    detail = asset.get("rights")
    require(isinstance(detail, dict) and detail.get("status") == "cleared", "Unknown or unsuitable footage rights")
    require(detail.get("conflicting_evidence") is False, "Unresolved or contradictory footage rights")
    require(all(detail.get(field) is True for field in ("commercial", "derivatives", "publication")),
            "Footage rights must permit commercial use, edits and publication")
    string(detail.get("evidence"), "footage license or permission evidence")
    day(detail.get("verified_at"), "rights review")
    license_id = detail.get("license")
    if license_id == "permission":
        require(provider.private, "Private permission requires a creator or user-supplied provider")
        string(detail.get("permission_record"), "private permission record")
    else:
        require(isinstance(license_id, str) and license_id in LICENSES, "Unknown or unsuitable footage license")
        require(detail.get("license_url") == LICENSES[license_id], "License URL conflicts with license ID")
        evidence = web_url(detail.get("evidence_url"), "license evidence")
        require(candidate.get("source_url") is not None
                and page_key(evidence) == page_key(candidate["source_url"])
                and page_key(evidence)[0] not in ("creativecommons.org", "www.creativecommons.org"),
                "License evidence must identify the specific clip on its source page")
        if license_id.startswith("CC-BY-SA-"):
            require(detail.get("accept_share_alike") is True, "Share-alike terms require explicit acceptance")
    audio = asset.get("audio")
    require(isinstance(audio, dict) and audio.get("policy") in ("absent", "discard", "same_license"),
            "Unknown or unsuitable source audio rights")
    if audio["policy"] == "same_license":
        string(audio.get("evidence"), "source audio clearance evidence")
        require(audio.get("conflicting_evidence") is False, "Unresolved or contradictory audio rights")


def asset_entries(payload: dict, limits: dict) -> list[tuple[dict, dict, FootageProvider]]:
    candidates = candidates_for(payload, limits)
    assets = index(payload.get("assets"), "assets", limits["candidate_clips"])
    used = set()
    entries = []
    for asset_id, asset in assets.items():
        require(asset.get("provenance", payload["provenance"]) == payload["provenance"],
                f"Asset {asset_id} provenance conflicts with its footage manifest")
        candidate_id = identifier(asset.get("candidate_id"), "asset candidate")
        candidate = candidates.get(candidate_id)
        require(candidate is not None and candidate["status"] == "candidate" and candidate_id not in used,
                f"Asset {asset_id} needs a unique eligible candidate")
        provider = PROVIDERS[candidate["provider"]]
        rights(asset, candidate, provider)
        require(is_digest(asset.get("sha256")), f"Invalid SHA-256 for asset {asset_id}")
        used.add(candidate_id)
        entries.append((asset, candidate, provider))
    return entries


def hash_local(path: Path, expected: str, copy: Path | None = None) -> None:
    """Check the exact bytes sent to the video probe or installed in the job."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_CLIP_BYTES,
                f"Expected a regular clip of 1 to {MAX_CLIP_BYTES} bytes: {path.name}")
        hashed = hashlib.sha256()
        total = 0
        with (copy.open("xb") if copy else nullcontext()) as output:
            while chunk := handle.read(1024 * 1024):
                total += len(chunk)
                require(total <= MAX_CLIP_BYTES, f"Clip exceeds size limit: {path.name}")
                hashed.update(chunk)
                if output is not None:
                    output.write(chunk)
            require(total == info.st_size and hashed.hexdigest() == expected,
                    f"Footage checksum mismatch: {path.name}")
            if output is not None:
                output.flush()
                os.fsync(output.fileno())


def probe_asset(path: Path, audio: dict) -> dict:
    technical = probe_media(path)
    streams = technical["streams"]
    require(len(streams) <= 64 and any(stream["codec_type"] == "video"
            and not stream.get("disposition", {}).get("attached_pic")
            and isinstance(stream.get("width"), int) and stream["width"] > 0
            and isinstance(stream.get("height"), int) and stream["height"] > 0 for stream in streams),
            "Footage must contain a playable video track")
    has_audio = any(stream["codec_type"] == "audio" for stream in streams)
    require(audio["policy"] != "absent" or not has_audio, "Clip contains audio despite an absent-audio declaration")
    return technical


def inspect_assets(payload: dict, base: Path, limits: dict, *, root: Path | None = None) -> dict:
    entries = asset_entries(payload, limits)
    with TemporaryDirectory(prefix="reelstudio-footage-", dir=root) as temp:
        validated = []
        staged = []
        for asset, candidate, provider in entries:
            source = provider.local_path(base, asset)
            copy = Path(temp) / f"{asset['id']}{source.suffix.lower()}"
            hash_local(source, asset["sha256"], copy)
            technical = probe_asset(copy, asset["audio"])
            result = {**asset, "title": candidate["title"], "provider": candidate["provider"],
                      "source_url": candidate.get("source_url"), "source_record": candidate.get("source_record"),
                      "technical": technical}
            if root is not None:
                name = f"footage/files/{asset['sha256']}{copy.suffix}"
                target = safe_child(root, name)
                result["local_file"] = name
                staged.append((copy, target, asset["sha256"]))
            validated.append(result)
        for copy, target, expected in staged:
            ensure_directory(target.parent)
            if target.exists():
                hash_local(target, expected)
            else:
                os.replace(copy, target)
                sync_directory(target.parent)
    return {**payload, "assets": validated}


ARTIFACTS = {"research": "research.json", "footage": "footage/manifest.json",
             "discovery": "footage/candidates.json"}
ACTIONS = {
    "research": "Review claim evidence and rerun research with a corrected manifest.",
    "footage": "Review discovery or supply an authorized local clip, its SHA-256 and rights with import-footage.",
}


def validate_input(kind: str, path: Path, limits: dict, *, job_root: Path | None = None) -> dict:
    payload = load_json(path)
    if kind == "research":
        validate_research(payload, limits)
        return {"claims": len(payload["claims"]), "queries": len(payload["queries"]),
                "provenance": payload["provenance"]}
    if "assets" not in payload:
        return {"candidates": len(candidates_for(payload, limits)), "assets": 0,
                "provenance": payload["provenance"]}
    checked = inspect_assets(payload, job_root if job_root is not None else path.parent, limits)
    return {"candidates": len(checked["candidates"]), "assets": len(checked["assets"]),
            "provenance": payload["provenance"]}


def manifest_bytes(path: Path) -> bytes:
    if not path.is_file():
        return b""
    with path.open("rb") as handle:
        data = handle.read(2 * 1024 * 1024 + 1)
    require(len(data) <= 2 * 1024 * 1024, "Published manifest exceeds the JSON size limit")
    return data


def snapshot_for(root: Path, step: str, fingerprint: str) -> Path:
    return safe_child(root, f".sourcing/{step}/{fingerprint}.json")


def verify_published(root: Path, state: dict, *, check_shots: bool = True) -> None:
    """Check committed inputs under the job lock and recover an interrupted alias write."""
    footage = None
    for step, action in ACTIONS.items():
        record = state["steps"].get(step)
        if not record or record["tool_version"] != VERSION:
            continue
        target = safe_child(root, ARTIFACTS[step])
        fingerprint = record["output_digest"]
        snapshot = manifest_bytes(snapshot_for(root, step, fingerprint))
        require(digest(snapshot) == fingerprint, f"Published {step} snapshot checksum mismatch. {action}")
        visible = manifest_bytes(target)
        if visible != snapshot:
            known_version = visible and manifest_bytes(snapshot_for(root, step, digest(visible))) == visible
            require(not target.exists() or known_version,
                    f"Published {step} artifact checksum mismatch. {action}")
            atomic_bytes(target, snapshot)
        if step == "footage":
            footage = load_json(target)
            merged = candidate_history(root, state, footage)
            for asset in footage["assets"]:
                key = asset["candidate_id"]
                require(merged[key]["status"] == "candidate", f"Installed clip {key} has a recorded rejection. {action}")
    if check_shots and "shots" in state["steps"]:
        from .shots import verify_published_shots
        verify_published_shots(root, state, footage)


def saved_candidates(root: Path) -> dict:
    target = safe_child(root, ARTIFACTS["discovery"])
    return candidates_for(load_json(target), DEFAULT_LIMITS) if target.exists() else {}


def candidate_history(root: Path, state: dict, manifest: dict | None = None) -> dict:
    record = state["steps"].get("footage")
    if manifest is None and record and record["tool_version"] == VERSION:
        target = snapshot_for(root, "footage", record["output_digest"])
        require(digest(manifest_bytes(target)) == record["output_digest"], "Published footage snapshot checksum mismatch")
        manifest = load_json(target)
    installed = candidates_for(manifest, DEFAULT_LIMITS) if manifest is not None else {}
    return merge_candidates(installed, saved_candidates(root), review=True)


def apply_discovery(root: Path, state: dict, payload: dict, limits: dict, *, review: bool = False) -> dict:
    merged = merge_candidates(candidate_history(root, state), candidates_for(payload, limits), review=review)
    rows(list(merged), "combined clip candidates", limits["candidate_clips"])
    return {**payload, "candidates": list(merged.values())}


def import_input(root: Path, kind: str, path: Path, limits: dict) -> dict:
    with job_lock(root):
        state = load_state(root)
        require(state["mode"] == "production", "Sourcing imports require a production job")
        step = "footage" if kind == "discovery" else kind
        try:
            payload = load_json(path)
            schema(payload)
            require(payload["provenance"] == "real", "Fixtures are ineligible for production jobs")
            target = safe_child(root, ARTIFACTS[kind])
            if kind == "research":
                validate_research(payload, limits)
                checked = payload
                summary = {"claims": len(payload["claims"]), "queries": len(payload["queries"])}
            elif kind == "discovery":
                require("assets" not in payload, "Discovery accepts candidate records only")
                checked = apply_discovery(root, state, payload, limits, review=True)
                summary = {"candidates": len(checked["candidates"])}
            else:
                base = root if path.absolute() == target.absolute() else path.parent
                checked = inspect_assets(apply_discovery(root, state, payload, limits), base, limits, root=root)
                summary = {"assets": len(checked["assets"]), "candidates": len(checked["candidates"])}
            output = json_bytes(checked)
            require(len(output) <= 2 * 1024 * 1024, "Published manifest exceeds the JSON size limit")
        except (JobError, OSError, UnicodeError) as exc:
            code = "discovery_input" if kind == "discovery" else "sourcing_input"
            blocker = {"step": step, "code": code, "message": str(exc), "action": ACTIONS[step]}
            current = state["blocker"]
            if current is None or (current["step"] == step and current != blocker):
                save_state(root, {**state, "blocker": blocker})
            raise JobError(f"{exc} {ACTIONS[step]}") from exc

        updated = state
        blocker = state["blocker"]
        if kind == "discovery":
            if blocker and blocker["code"] == "discovery_input":
                updated = {**state, "blocker": None}
        else:
            fingerprint = digest(output)
            snapshot = snapshot_for(root, step, fingerprint)
            if manifest_bytes(snapshot) != output:
                atomic_bytes(snapshot, output)
            updated = record_step(state, step, fingerprint, fingerprint, VERSION)
            preserved = blocker if blocker and blocker["step"] != step else None
            updated = {**updated, "blocker": preserved}
        if kind != "discovery" and updated != state:
            save_state(root, updated)
        if manifest_bytes(target) != output:
            atomic_bytes(target, output)
        if kind == "discovery" and updated != state:
            save_state(root, updated)
        return {**summary, "artifact": ARTIFACTS[kind], "status": updated["status"]}
