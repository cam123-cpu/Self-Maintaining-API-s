"""Small in-memory versions of the other packages, built from `interfaces.py`.

They work on a toy provider: `old_name(` becomes `new_name(`, and `model_name(` needs the model. The gate and
the ledger are simple but honest, so a wrong pipeline shows up as a wrong label or an invalid bundle.
"""

import base64
import difflib
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from sma import contracts as c
from sma.errors import EditError
from sma.interfaces import artifacts
from sma.pipeline import Modules

QUOTE = c.Replacement(
    target="new_name",
    basis="provider_quote",
    quote="Use new_name instead",
    source_url="https://docs.acmepay.example/changes",
)


def make_change(release_id: str, old: str, new: str | None, *, inferred: bool = False) -> c.ChangeSpec:
    """With `new` the change has a codemod; without it only a stated replacement."""
    replacement = c.Replacement(target="new_name", basis="inferred") if inferred else QUOTE
    return c.make_change(
        c.ChangeBody(
            release_id=release_id,
            surface="python_sdk",
            kind="sdk.symbol_removed_or_renamed",
            location=c.ChangeLocation(
                symbol=c.SymbolRef(module="acmepay", name=old, kind="function", access=[f"acmepay:{old}"])
            ),
            contract_effect="breaking",
            basis="diff",
            replacement=replacement,
            transform=c.RenameSymbol(new_name=new) if new else None,
            works_on="both",
            evidence=[c.Evidence(source="old_sdk", sha256="0" * 64)],
        )
    )


def make_release(*, inferred: bool = False, provider: str = "acmepay", to_version: str = "2.0") -> c.Release:
    shas = (artifacts().put(b"old"), artifacts().put(b"new"))
    identities = [
        c.ArtifactIdentity(method="wheel_metadata", name="acmepay", version=version, sha256=sha)
        for version, sha in zip(("1.0", to_version), shas, strict=True)
    ]
    release_id = c.compute_release_id(provider, "acmepay", "python_sdk", *identities)
    return c.Release(
        id=release_id,
        provider=provider,
        package="acmepay",
        surface="python_sdk",
        from_version="1.0",
        to_version=to_version,
        from_sha=shas[0],
        to_sha=shas[1],
        from_identity=identities[0],
        to_identity=identities[1],
        changes=[
            make_change(release_id, "old_name", "new_name", inferred=inferred),
            make_change(release_id, "model_name", None),
        ],
    )


@dataclass
class World:
    """What the fakes answer with, and what they were asked. Tests change the fields."""

    files: dict[str, str] = field(default_factory=lambda: {"shop.py": "a = old_name(1)\n"})
    complete: bool = True
    label_tests: bool = True  # tests "ran" and passed
    delivery_mode: str = "pull_request"
    review: c.ReviewResult = field(default_factory=lambda: c.ReviewResult(status="no_objection"))
    calls: list[str] = field(default_factory=list)
    reviewed: list[str] = field(default_factory=list)
    hooks: dict[str, object] = field(default_factory=dict)  # name -> callable run at the start of a call
    release: c.Release | None = None

    def enter(self, name: str) -> object:
        self.calls.append(name)
        hook = self.hooks.get(name)
        return hook() if callable(hook) else None

    def modules(self) -> Modules:
        return Modules(
            detect=SimpleNamespace(build_release=self.build_release),
            safety=SimpleNamespace(
                take_snapshot=self.take_snapshot, apply_edits=self.apply_edits, make_patch=self.make_patch
            ),
            scan=SimpleNamespace(scan=self.scan),
            fix=SimpleNamespace(plan=self.plan, codemod=self.codemod),
            llm=SimpleNamespace(propose=self.propose, review=self.review_patch),
            verify=SimpleNamespace(verify=self.verify),
            publish=SimpleNamespace(
                compose=self.compose, deliver=self.deliver, download_archive=self.download_archive
            ),
        )

    # detect
    def build_release(self, provider, from_version, to_version, old_path: Path, new_path: Path) -> c.Release:
        self.enter("detect")
        return self.release or make_release(provider=provider)

    # safety
    def take_snapshot(self, repo: c.Repo, archive: c.RepoArchive | None = None) -> c.Snapshot:
        self.enter("snapshot")
        assert (archive is not None) == (repo.source == "github")
        return snapshot_of(repo.id, self.files, archive.base_sha if archive else None)

    def apply_edits(self, snapshot: c.Snapshot, edits: Sequence[c.Edit]) -> c.Snapshot:
        self.enter("apply_edits")
        texts = {file.path: artifacts().get(file.sha256) for file in snapshot.files}
        last: dict[str, int] = {}
        for edit in sorted(edits, key=lambda item: (item.start_byte, item.end_byte), reverse=True):
            if edit.end_byte > last.get(edit.path, len(texts[edit.path])):
                raise EditError("overlap")
            last[edit.path] = edit.start_byte
            raw = texts[edit.path]
            texts[edit.path] = raw[: edit.start_byte] + edit.replacement + raw[edit.end_byte :]
        decoded = {path: raw.decode() for path, raw in texts.items()}
        return snapshot_of(snapshot.repo_id, decoded, snapshot.base_sha)

    def make_patch(self, before: c.Snapshot, after: c.Snapshot) -> str:
        parts = []
        for old, new in zip(before.files, after.files, strict=True):
            texts = [artifacts().get(item.sha256).decode().splitlines(True) for item in (old, new)]
            parts += difflib.unified_diff(*texts, f"a/{old.path}", f"b/{new.path}")
        return "".join(parts)

    # scan
    def scan(self, snapshot: c.Snapshot, release: c.Release) -> c.ScanReport:
        self.enter("scan")
        sites = []
        for file in snapshot.files:
            raw = artifacts().get(file.sha256)
            for change in release.changes:
                name = change.location.symbol.name.encode()
                for match in re.finditer(rb"\b" + name + rb"\b", raw):
                    sites.append(make_site(file.path, raw, change.id, *match.span()))
        sites.sort(key=lambda site: (site.path, site.start_byte, site.change_id))
        skipped = () if self.complete else [c.SkippedFile(path="bad.py", code="parse_error", detail="Broken")]
        return c.ScanReport(
            snapshot_id=snapshot.id,
            release_id=release.id,
            sites=sites,
            skipped=skipped,
            complete=self.complete,
            detected_version=c.DetectedVersion(value="1.0", source="manifest", path="requirements.txt"),
        )

    # fix
    def plan(self, scan, release, approvals, repo, has_model, abstentions=()) -> c.Plan:
        self.enter("plan")
        gave_up = {item.site_id: item for item in abstentions}
        by_change = {item.change_id: item for item in approvals}
        changes = {item.id: item for item in release.changes}
        routes = []
        for site in scan.sites:
            change, approval = changes[site.change_id], by_change.get(site.change_id)
            if site.id in gave_up:
                route, reason, detail = "report", gave_up[site.id].code, gave_up[site.id].detail
            elif approval is None or not approval.permits(change):
                route, reason, detail = "report", "not_approved", "The change is not approved"
            elif change.transform is not None:
                route, reason, detail = "codemod", "codemod_ready", "Ready"
            elif not repo.allow_model:
                route, reason, detail = "report", "model_not_allowed", "Model use is off"
            elif not has_model:
                route, reason, detail = "report", "no_model_key", "No API key"
            else:
                route, reason, detail = "model", "model_ready", "Ready"
            routes.append(c.SiteRoute(site_id=site.id, route=route, reason=reason, detail=detail))
        fixes = any(route.route != "report" for route in routes)
        mode = self.delivery_mode if fixes else "report_only"
        if not routes and scan.complete:
            mode = "no_action"
        return c.Plan(
            snapshot_id=scan.snapshot_id,
            release_id=release.id,
            delivery_mode=mode,
            reason=f"Planned as {mode}",
            routes=routes,
            required_upgrade="Upgrade acmepay to 2.0" if mode == "patch_only" else None,
        )

    def codemod(self, snapshot, site, change) -> list[c.Edit] | c.Abstention:
        special = self.enter("codemod")
        if special is not None:
            return special
        return [make_edit(snapshot, site, b"new_name", "codemod")]

    # llm
    def propose(self, snapshot, site, change, budget) -> list[c.Edit] | c.Abstention:
        special = self.enter("propose")
        budget.settle(budget.reserve(300_000), 1_000)
        return special if special is not None else [make_edit(snapshot, site, b"new_name", "model")]

    def review_patch(self, changes, patch_text, report, budget) -> c.ReviewResult:
        self.enter("review")
        self.reviewed.append(patch_text)
        return self.review

    # verify
    def verify(self, before, after, scan, plan, edits, release, runner) -> c.VerificationReport:
        self.enter("verify")
        patch = self.make_patch(before, after)
        languages, site_ids = ("python",), dict.fromkeys(edit.site_id for edit in edits)
        evil = "evil" in patch
        resolved = all(route.route != "report" for route in plan.routes)
        has_model = any(edit.author == "model" for edit in edits)
        status = dict.fromkeys(c.CHECK_NAMES, "passed") | {
            "types_delta": "not_run",
            "forbidden_content": "failed" if evil else "passed",
            "secrets": "failed" if "topsecret" in patch else "passed",
            "sites_resolved": "passed" if resolved else "failed",
        }
        if not self.label_tests:
            status |= dict.fromkeys(("tests_baseline", "tests_after", "changed_lines_executed"), "not_run")
        checks = [
            c.Check(name=name, status=status[name], detail=f"fake {name}", command="pytest")
            for name in c.CHECK_NAMES
        ]
        sites = [
            c.SiteVerification(site_id=key, contract="passed", executed=self.label_tests or None)
            for key in site_ids
        ]
        suite = c.SuiteResult(
            command="pytest", exit_code=0, duration_ms=1, cases=[c.CaseResult(name="t", status="passed")]
        )
        return c.VerificationReport(
            snapshot_id=before.id,
            patch_id=c.compute_patch_id(patch),
            languages=languages,
            has_model_edits=has_model,
            checks=checks,
            sites=sites,
            tests=c.SuiteComparison(before=suite, after=suite) if self.label_tests else None,
            label=c.ceiling_label(checks, sites, languages, has_model),
        )

    # publish
    def download_archive(self, repo: c.Repo) -> c.RepoArchive:
        self.enter("download")
        return c.RepoArchive(sha256=artifacts().put(b"tar"), base_sha="ab" * 20)

    def compose(self, bundle: c.RunBundle) -> c.PullRequestDraft:
        self.enter("compose")
        key = c.compute_change_key(bundle.repo, bundle.release)
        before = {file.path: file for file in bundle.snapshot.files}
        return c.PullRequestDraft(
            change_key=key,
            repo_id=bundle.repo.id,
            branch=c.branch_for(key),
            base_branch=bundle.repo.base_branch,
            base_sha=bundle.snapshot.base_sha,
            title="Update acmepay",
            body=f"Body\n{c.marker_for(key)}",
            is_draft=c.decide_outcome(bundle) == "draft_pull_request",
            patch=bundle.patch,
            files=[
                c.FileChange(
                    path=file.path,
                    mode=file.mode,
                    before_sha256=before[file.path].sha256,
                    after_sha256=file.sha256,
                )
                for file in bundle.after.files
                if file.sha256 != before[file.path].sha256
            ],
        )

    def deliver(self, draft: c.PullRequestDraft, target: c.DeliveryTarget, check_stop) -> c.Delivery:
        self.enter(f"deliver:{target.mode}")
        if target.mode == "github":
            if "existing_pr" not in self.hooks:
                check_stop()
            return c.Delivery(
                change_key=draft.change_key,
                mode="github",
                state=self.hooks.get("existing_pr", "open"),
                url="https://github.com/acme/shop/pull/1",
            )
        check_stop()
        return c.Delivery(change_key=draft.change_key, mode="dry_run", state="planned")


def snapshot_of(repo_id: str, files: dict[str, str], base_sha: str | None = None) -> c.Snapshot:
    items = [
        c.SnapshotFile(
            path=path, size=len(text.encode()), mode="100644", sha256=artifacts().put(text.encode())
        )
        for path, text in sorted(files.items())
    ]
    snapshot_id = c.compute_snapshot_id(repo_id, "main", base_sha, items)
    return c.Snapshot(id=snapshot_id, repo_id=repo_id, base_ref="main", base_sha=base_sha, files=items)


def make_site(path: str, raw: bytes, change_id: str, start: int, end: int) -> c.CallSite:
    line_start = raw.rfind(b"\n", 0, start) + 1
    line_end = raw.find(b"\n", end)
    line = raw[:start].count(b"\n") + 1
    return c.CallSite(
        id=c.compute_site_id(change_id, path, start, end),
        change_id=change_id,
        language="python",
        path=path,
        start_byte=start,
        end_byte=end,
        line=line,
        end_line=line,
        target="acmepay.name",
        confidence="exact",
        reason="Imported name",
        window=c.Span(start_byte=line_start, end_byte=len(raw) if line_end == -1 else line_end),
    )


def make_edit(snapshot: c.Snapshot, site: c.CallSite, new: bytes, author: str, span=None) -> c.Edit:
    start, end = span or (site.start_byte, site.end_byte)
    sha = next(file.sha256 for file in snapshot.files if file.path == site.path)
    return c.Edit(
        path=site.path,
        file_sha256=sha,
        start_byte=start,
        end_byte=end,
        replacement_b64=base64.b64encode(new).decode(),
        site_id=site.id,
        author=author,
    )
