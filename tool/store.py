"""Team storage: keeps the 'data' folder (pump report history, dynacards, wells master) in a private GitHub repo.

Use a SEPARATE private repository for the data (not the app repository), so saving data never redeploys the app.
Secrets needed in Streamlit:  GITHUB_TOKEN, GITHUB_DATA_REPO ("owner/repo"), optional GITHUB_DATA_BRANCH (default main).
The token needs 'Contents: read and write' permission on that one repository (fine-grained token).
"""
import base64
import hashlib
import os
from urllib.parse import quote

API = "https://api.github.com"
PREFIX = "data"  # folder inside the data repo


def snapshot(folder):
    """{relative path: sha1} of every file below folder."""
    snap = {}
    for root, _, names in os.walk(folder):
        for n in names:
            p = os.path.join(root, n)
            rel = os.path.relpath(p, folder).replace(os.sep, "/")
            with open(p, "rb") as fh:
                snap[rel] = hashlib.sha1(fh.read()).hexdigest()
    return snap


def changed_files(before, after):
    return sorted(rel for rel, h in after.items() if before.get(rel) != h)


class GitHubSync:
    MUTABLE = ("settings/wells_master.xlsx", "chat_history/master.txt")  # files that may be overwritten; everything else is create-only

    def __init__(self, repo, token, branch="main", session=None):
        import requests
        self.repo, self.branch = repo, branch
        self.s = session or requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                               "X-GitHub-Api-Version": "2022-11-28"})

    @classmethod
    def from_secrets(cls, get):
        """get(name) -> value or None. Returns None when team storage is not configured."""
        token, repo = get("GITHUB_TOKEN"), get("GITHUB_DATA_REPO")
        if not token or not repo:
            return None
        return cls(repo, token, get("GITHUB_DATA_BRANCH") or "main")

    def _url(self, path):
        return f"{API}/repos/{self.repo}/{path}"

    def pull(self, local_folder):
        """Download everything under data/ in the repo into local_folder. Returns number of files."""
        os.makedirs(local_folder, exist_ok=True)
        r = self.s.get(self._url(f"git/trees/{quote(self.branch)}?recursive=1"))
        if r.status_code == 404:
            raise RuntimeError(f"Team storage not found: check GITHUB_DATA_REPO / GITHUB_DATA_BRANCH ({self.repo}, {self.branch}).")
        r.raise_for_status()
        n = 0
        for item in r.json().get("tree", []):
            if item.get("type") != "blob" or not item["path"].startswith(PREFIX + "/"):
                continue
            blob = self.s.get(self._url(f"git/blobs/{item['sha']}"))
            blob.raise_for_status()
            rel = item["path"][len(PREFIX) + 1:]
            dest = os.path.join(local_folder, *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(base64.b64decode(blob.json()["content"]))
            n += 1
        return n

    def push(self, local_folder, rel_paths, message="Update report data"):
        """Upload files. Returns (saved, skipped, errors)."""
        saved, skipped, errors = 0, 0, []
        for rel in rel_paths:
            with open(os.path.join(local_folder, *rel.split("/")), "rb") as fh:
                content = base64.b64encode(fh.read()).decode()
            path = quote(f"{PREFIX}/{rel}")
            body = {"message": f"{message}: {rel}", "content": content, "branch": self.branch}
            r = self.s.put(self._url(f"contents/{path}"), json=body)
            if r.status_code in (200, 201):
                saved += 1
            elif r.status_code in (409, 422):  # already exists
                if rel in self.MUTABLE:
                    g = self.s.get(self._url(f"contents/{path}?ref={quote(self.branch)}"))
                    if g.status_code == 200:
                        body["sha"] = g.json()["sha"]
                        r2 = self.s.put(self._url(f"contents/{path}"), json=body)
                        if r2.status_code in (200, 201):
                            saved += 1
                            continue
                        errors.append(f"{rel}: {r2.status_code}")
                        continue
                skipped += 1
            else:
                errors.append(f"{rel}: {r.status_code} {r.text[:120]}")
        return saved, skipped, errors
