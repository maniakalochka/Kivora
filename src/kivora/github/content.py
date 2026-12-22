import base64
import binascii
import re
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel

from kivora.github.client import GitHub, GitHubError, parse
from kivora.github.connect import RemoteRepo

MAX_FILE = 1024 * 1024
MAX_PATCHES = 2 * 1024 * 1024
SHA = re.compile(r"[0-9a-f]{40}")


class Source[T](BaseModel):
    status: Literal["ok", "partial", "unavailable"]
    url: str
    data: T | None = None
    reason: str | None = None


class Patch(BaseModel):
    filename: str
    previous_filename: str | None = None
    status: str
    additions: int
    deletions: int
    patch: str | None = None


class RelatedIssue(BaseModel):
    number: int
    title: str
    url: str
    state: str


def allowed(path: str) -> bool:
    parts = path.casefold().split("/")
    if len(parts) > 20 or len(path) > 1024 or "\\" in path or "\x00" in path:
        return False
    return all(
        part not in {"", ".", "..", ".git", ".ssh", "id_rsa", "id_ed25519", ".npmrc"}
        and not part.startswith(".env")
        and not part.endswith((".key", ".pem", ".p12", ".pfx"))
        for part in parts
    )


async def file_text(
    gh: GitHub, token: str, repo: RemoteRepo, path: str, ref: str | None
) -> Source[str]:
    if not allowed(path):
        raise GitHubError("path_denied")
    prefix = f"/repos/{repo.full_name}"
    params = {"per_page": "1"}
    if ref:
        params["sha"] = ref
    commits = gh.json(await gh.request(prefix + "/commits", token, params=params))
    if not isinstance(commits, list) or not commits:
        raise GitHubError("ref_unavailable")
    commit = commits[0]["sha"]
    tree = commits[0]["commit"]["tree"]["sha"]
    url = f"{repo.html_url}/blob/{commit}/{quote(path)}"
    # Resolve each component at a fixed commit. Never follow symlinks or submodules.
    parts = path.split("/")
    for index, name in enumerate(parts):
        if not SHA.fullmatch(tree):
            raise GitHubError("incomplete_response")
        listing = await gh.obj(f"{prefix}/git/trees/{tree}", token)
        entry = next((x for x in listing["tree"] if x["path"] == name), None)
        if entry is None:
            return Source(
                status="unavailable",
                url=url,
                reason="truncated_tree" if listing.get("truncated") else "not_found",
            )
        if index < len(parts) - 1:
            if entry["type"] != "tree":
                raise GitHubError("path_denied")
            tree = entry["sha"]
            continue
        if entry["type"] != "blob" or entry["mode"] not in {"100644", "100755"}:
            raise GitHubError("path_denied")
        if entry["size"] > MAX_FILE:
            raise GitHubError("too_large")
        sha = entry["sha"]
        if not SHA.fullmatch(sha):
            raise GitHubError("incomplete_response")
        blob = await gh.obj(f"{prefix}/git/blobs/{sha}", token, limit=2 * MAX_FILE)
        if blob.get("encoding") != "base64" or blob.get("truncated"):
            raise GitHubError("incomplete_response")
        try:
            content = base64.b64decode("".join(blob["content"].split()), validate=True)
            text = content.decode("utf-8")
        except binascii.Error, UnicodeError, ValueError:
            raise GitHubError("invalid_or_binary_file") from None
        if len(content) != entry["size"] or len(content) != blob["size"]:
            raise GitHubError("size_mismatch")
        if "\x00" in text or text.startswith("version https://git-lfs.github.com/spec/"):
            raise GitHubError("binary_or_lfs")
        return Source(status="ok", url=url, data=text)
    raise GitHubError("path_denied")


async def pull_diff(gh: GitHub, token: str, repo: RemoteRepo, number: int) -> Source[list[Patch]]:
    if type(number) is not int or number < 1:
        raise GitHubError("invalid_pull_number")
    path = f"/repos/{repo.full_name}/pulls/{number}"
    meta = await gh.obj(path, token)
    url = meta["html_url"] + "/files"
    patches: list[Patch] = []
    size = 0
    reason = None
    try:
        async for page in gh.pages(path + "/files", token):
            for row in page:
                patch = parse(Patch, row)
                if not allowed(patch.filename) or (
                    patch.previous_filename and not allowed(patch.previous_filename)
                ):
                    patch.patch = None
                text = patch.patch or ""
                size += len(text.encode())
                if size > MAX_PATCHES:
                    return Source(status="partial", url=url, data=patches, reason="diff_size_limit")
                lines = text.splitlines()
                if (
                    not text
                    or sum(line.startswith("+") for line in lines) != patch.additions
                    or sum(line.startswith("-") for line in lines) != patch.deletions
                ):
                    reason = "missing_or_incomplete_patch"
                patches.append(patch)
        if len({p.filename for p in patches}) != meta["changed_files"]:
            reason = "file_count_mismatch"
        latest = await gh.obj(path, token)
        if any(meta[side]["sha"] != latest[side]["sha"] for side in ("base", "head")):
            reason = "pull_changed_during_read"
    except GitHubError as exc:
        if not patches or exc.code in {"access_denied", "not_found", "rate_limited"}:
            raise
        reason = exc.code
    return Source(status="partial" if reason else "ok", url=url, data=patches, reason=reason)


LINKED_ISSUES = """
query($owner:String!, $repo:String!, $number:Int!) {
  repository(owner:$owner, name:$repo) {
    pullRequest(number:$number) {
      closingIssuesReferences(first:100) {
        nodes { number title url state repository { databaseId } }
        pageInfo { hasNextPage }
      }
    }
  }
}
"""


async def closing_issues(
    gh: GitHub, token: str, repo: RemoteRepo, number: int
) -> Source[list[RelatedIssue]]:
    owner, name = repo.full_name.split("/")
    result = await gh.obj(
        "/graphql",
        token,
        body={
            "query": LINKED_ISSUES,
            "variables": {"owner": owner, "repo": name, "number": number},
        },
    )
    if not result.get("data"):
        raise GitHubError("graphql_unavailable")
    connection = result["data"]["repository"]["pullRequest"]["closingIssuesReferences"]
    issues = []
    partial = bool(result.get("errors") or connection["pageInfo"]["hasNextPage"])
    for row in connection["nodes"]:
        if not row or (row.get("repository") or {}).get("databaseId") != repo.id:
            partial = True
            continue
        issues.append(parse(RelatedIssue, row))
    return Source(
        status="partial" if partial else "ok",
        url=f"{repo.html_url}/pull/{number}",
        data=issues,
        reason="limited_or_inaccessible_links" if partial else None,
    )
