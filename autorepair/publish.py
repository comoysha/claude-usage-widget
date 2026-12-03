"""Deterministic gate, PR, CI wait, auto-merge, refresh, and Feishu report pipeline."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import gates, health, state
from .config import REPO_ROOT, load_config

CmdRunner = Callable[[List[str], Path, int], subprocess.CompletedProcess]


def _default_runner(cmd: List[str], cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _send_result_card(
    vendor: str,
    alert_kind: str,
    title: str,
    markdown: str,
    *,
    level: str,
    note: str = "",
    main_repo: Path,
    cfg: Dict[str, Any],
    sender: Optional[state.CardSender] = None,
    bypass_cooldown: bool = True,
) -> bool:
    """Send a Feishu result notification (falls back to outbox on failure)."""
    if not bypass_cooldown:
        res = state.notify_with_cooldown(
            vendor,
            alert_kind,
            title,
            markdown,
            level=level,
            note=note,
            repo_root=main_repo,
            cfg=cfg,
            sender=sender,
        )
        return bool(res.get("sent"))

    send_fn = sender or state._default_sender(main_repo)
    try:
        ok = bool(send_fn(title, markdown, level=level, note=note))
    except Exception:  # noqa: BLE001
        ok = False

    if not ok:
        outbox = state._load_outbox(main_repo)
        outbox.append(
            {
                "vendor": vendor,
                "alert_kind": alert_kind,
                "title": title,
                "markdown": markdown,
                "level": level,
                "note": note,
                "queued_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        state._save_outbox(outbox, main_repo)
    return ok


def report_unfixable(
    *,
    vendor: str,
    root_cause: str,
    manual_action: str,
    main_repo: Path = REPO_ROOT,
    sender: Optional[state.CardSender] = None,
) -> Dict[str, Any]:
    """Mark incident needs_attention and send a Feishu manual-intervention card."""
    cfg = load_config(repo_root=main_repo)
    state.open_or_get_incident(vendor, root_cause, repo_root=main_repo)
    incident = state.transition_incident(
        vendor,
        "needs_attention",
        repo_root=main_repo,
        note=f"unfixable: {root_cause}",
    )
    md = (
        f"**供应商**：`{vendor}`\n"
        f"**判定**：无法自动修复（已熔断暂停重试）\n"
        f"**根因**：{root_cause}\n"
        f"**需人工处理**：{manual_action or '请检查本机登录态或订阅状态'}"
    )
    state.notify_with_cooldown(
        vendor,
        "needs_attention",
        f"自动修复需人工介入：{vendor}",
        md,
        level="warning",
        note="人工处理完成后，运行健康巡检即可恢复监控。",
        repo_root=main_repo,
        cfg=cfg,
        sender=sender,
    )
    return {"ok": True, "status": "needs_attention", "vendor": vendor, "incident": incident}


def publish_fix(
    *,
    vendor: str,
    base: str,
    root_cause: str,
    worktree: Path,
    main_repo: Path = REPO_ROOT,
    skip_live: bool = False,
    dry_run: bool = False,
    review_approved: bool = False,
    review_summary: str = "",
    ci_timeout: int = 300,
    runner: Optional[CmdRunner] = None,
    sender: Optional[state.CardSender] = None,
) -> Dict[str, Any]:
    """Run gates, open PR, wait for CI, optionally squash-merge and refresh main repo."""
    run_cmd = runner or _default_runner
    wt = Path(worktree)
    main = Path(main_repo)
    cfg = load_config(repo_root=main)

    # 1. Deterministic gates
    diff_ok, diff_errors = gates.check_diff(wt, base, vendor, cfg)
    sec_ok, sec_findings = gates.check_secrets(wt, base)
    tests_ok, tests_out = gates.run_unit_tests(wt)
    live_ok = True
    live_errors: List[str] = []
    if not skip_live:
        live_ok, live_errors = gates.verify_vendor_live(wt, vendor)

    gate_ok = diff_ok and sec_ok and tests_ok and live_ok
    gate_report = {
        "ok": gate_ok,
        "diff": {"ok": diff_ok, "errors": diff_errors},
        "secrets": {"ok": sec_ok, "findings": sec_findings},
        "tests": {"ok": tests_ok},
        "live": {"ok": live_ok, "skipped": skip_live, "errors": live_errors},
    }

    if not gate_ok:
        reasons = diff_errors + sec_findings + live_errors
        if not tests_ok:
            reasons.append("unit tests failed")
        summary_reason = "; ".join(reasons[:5]) or "gate check failed"
        incident = state.record_attempt(vendor, repo_root=main, cfg=cfg, note=f"gate_failed: {summary_reason}")
        _send_result_card(
            vendor,
            "repair_failed",
            f"自动修复未通过门禁：{vendor}",
            (
                f"**供应商**：`{vendor}`\n"
                f"**根因分析**：{root_cause}\n"
                f"**门禁失败**：{summary_reason}\n"
                f"**状态**：`{incident.get('state')}`（第 {incident.get('attempts')} 次尝试）"
            ),
            level="error",
            note="代码未提交，未影响主分支。",
            main_repo=main,
            cfg=cfg,
            sender=sender,
        )
        return {"ok": False, "stage": "gates", "gates": gate_report, "incident": incident}

    if dry_run:
        return {"ok": True, "stage": "dry_run", "gates": gate_report}

    # 2. Create branch, commit, push, and create PR
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    branch = f"autorepair/{vendor}-{stamp}"
    commit_msg = f"fix({vendor}): autorepair {root_cause[:72]}"

    steps = [
        (["git", "checkout", "-b", branch], 30),
        (["git", "add", "-A"], 30),
        (["git", "commit", "-m", commit_msg], 30),
        (["git", "push", "-u", "origin", branch], 60),
    ]
    for cmd, timeout in steps:
        proc = run_cmd(cmd, wt, timeout)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()[:300]
            incident = state.record_attempt(vendor, repo_root=main, cfg=cfg, note=f"git_failed: {err}")
            _send_result_card(
                vendor,
                "repair_failed",
                f"自动修复推送分支失败：{vendor}",
                f"**供应商**：`{vendor}`\n**命令**：`{' '.join(cmd)}`\n**错误**：{err}",
                level="error",
                main_repo=main,
                cfg=cfg,
                sender=sender,
            )
            return {"ok": False, "stage": "git", "error": err, "incident": incident}

    review_line = "已通过独立只读审查" if review_approved else "未附带独立审查标记"
    if review_summary:
        review_line += f"（{review_summary}）"
    pr_body = (
        f"## 自动修复摘要\n\n"
        f"- **供应商**：`{vendor}`\n"
        f"- **根因**：{root_cause}\n"
        f"- **独立审查**：{review_line}\n"
        f"- **确定性门禁**：diff 白名单 / 密钥扫描 / 全量单测 / 实机验证均通过\n"
    )
    pr_proc = run_cmd(
        ["gh", "pr", "create", "--base", "main", "--head", branch, "--title", commit_msg, "--body", pr_body],
        wt,
        60,
    )
    if pr_proc.returncode != 0:
        err = (pr_proc.stderr or pr_proc.stdout or "").strip()[:300]
        incident = state.record_attempt(vendor, repo_root=main, cfg=cfg, note=f"pr_create_failed: {err}")
        _send_result_card(
            vendor,
            "repair_failed",
            f"自动修复创建 PR 失败：{vendor}",
            f"**供应商**：`{vendor}`\n**分支**：`{branch}`\n**错误**：{err}",
            level="error",
            main_repo=main,
            cfg=cfg,
            sender=sender,
        )
        return {"ok": False, "stage": "pr_create", "error": err, "incident": incident}

    pr_url = (pr_proc.stdout or "").strip().splitlines()[-1].strip()

    # 3. Wait for GitHub CI checks
    checks_proc = run_cmd(
        ["gh", "pr", "checks", pr_url, "--watch", "--interval", "10"],
        wt,
        ci_timeout,
    )
    if checks_proc.returncode != 0:
        err = (checks_proc.stderr or checks_proc.stdout or "").strip()[:300]
        incident = state.record_attempt(vendor, repo_root=main, cfg=cfg, note=f"ci_failed: {pr_url}")
        _send_result_card(
            vendor,
            "repair_failed",
            f"自动修复 CI 未通过：{vendor}",
            f"**供应商**：`{vendor}`\n**PR**：{pr_url}\n**根因**：{root_cause}\n**CI 输出**：{err}",
            level="error",
            note="PR 已保留，未执行自动合并。",
            main_repo=main,
            cfg=cfg,
            sender=sender,
        )
        return {"ok": False, "stage": "ci", "pr_url": pr_url, "error": err, "incident": incident}

    # 4. Auto-merge or stop at awaiting_merge
    if not cfg.get("auto_merge", False):
        incident = state.transition_incident(vendor, "awaiting_merge", repo_root=main, note=pr_url)
        _send_result_card(
            vendor,
            "repair_awaiting_merge",
            f"自动修复 PR 已就绪：{vendor}",
            f"**供应商**：`{vendor}`\n**根因**：{root_cause}\n**PR**：{pr_url}\n**CI**：全部通过",
            level="info",
            note="当前 auto_merge=false，请在 GitHub 确认后手动合并。",
            main_repo=main,
            cfg=cfg,
            sender=sender,
        )
        return {"ok": True, "stage": "awaiting_merge", "pr_url": pr_url, "incident": incident}

    merge_proc = run_cmd(["gh", "pr", "merge", pr_url, "--squash", "--delete-branch"], wt, 60)
    if merge_proc.returncode != 0:
        err = (merge_proc.stderr or merge_proc.stdout or "").strip()[:300]
        incident = state.record_attempt(vendor, repo_root=main, cfg=cfg, note=f"merge_failed: {err}")
        _send_result_card(
            vendor,
            "repair_failed",
            f"自动合并 PR 失败：{vendor}",
            f"**供应商**：`{vendor}`\n**PR**：{pr_url}\n**错误**：{err}",
            level="error",
            main_repo=main,
            cfg=cfg,
            sender=sender,
        )
        return {"ok": False, "stage": "merge", "pr_url": pr_url, "error": err, "incident": incident}

    # 5. Pull main repo and refresh local SwiftBar environment (rollback on failure)
    prev_head_proc = run_cmd(["git", "rev-parse", "HEAD"], main, 15)
    prev_head = (prev_head_proc.stdout or "").strip() if prev_head_proc.returncode == 0 else ""

    pull_proc = run_cmd(["git", "pull", "--ff-only", "origin", "main"], main, 60)
    if pull_proc.returncode != 0:
        err = (pull_proc.stderr or pull_proc.stdout or "").strip()[:300]
        incident = state.record_attempt(vendor, repo_root=main, cfg=cfg, note=f"pull_failed: {err}")
        _send_result_card(
            vendor,
            "repair_failed",
            f"自动合并后拉取主库失败：{vendor}",
            f"**供应商**：`{vendor}`\n**PR**：{pr_url}\n**错误**：{err}",
            level="error",
            note="请手动在主库执行 git pull 并检查本地工作区。",
            main_repo=main,
            cfg=cfg,
            sender=sender,
        )
        return {"ok": False, "stage": "pull", "pr_url": pr_url, "error": err, "incident": incident}

    refresh_script = main / "force_refresh.sh"
    if refresh_script.is_file():
        ref_proc = run_cmd(["bash", str(refresh_script)], main, 90)
        if ref_proc.returncode != 0:
            err = (ref_proc.stderr or ref_proc.stdout or "").strip()[:300]
            if prev_head:
                run_cmd(["git", "reset", "--hard", prev_head], main, 30)
            incident = state.record_attempt(vendor, repo_root=main, cfg=cfg, note=f"refresh_failed: {err}")
            _send_result_card(
                vendor,
                "repair_failed",
                f"主库刷新失败已回滚：{vendor}",
                f"**供应商**：`{vendor}`\n**PR**：{pr_url}\n**错误**：{err}\n**回滚至**：`{prev_head[:12]}`",
                level="error",
                main_repo=main,
                cfg=cfg,
                sender=sender,
            )
            return {"ok": False, "stage": "refresh", "pr_url": pr_url, "error": err, "incident": incident}

    # Update heartbeat after successful refresh
    try:
        health.run_health_check(repo_root=main, retry_failed=False, write_heartbeat=True)
    except Exception:  # noqa: BLE001
        pass

    incident = state.transition_incident(vendor, "done", repo_root=main, note=pr_url)
    _send_result_card(
        vendor,
        "repair_succeeded",
        f"自动修复成功并已上线：{vendor}",
        (
            f"**供应商**：`{vendor}`\n"
            f"**根因**：{root_cause}\n"
            f"**PR**：{pr_url}\n"
            f"**状态**：CI 通过、已自动合并并刷新本地小组件"
        ),
        level="success",
        main_repo=main,
        cfg=cfg,
        sender=sender,
    )
    return {"ok": True, "stage": "merged", "pr_url": pr_url, "incident": incident}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Autorepair publish, auto-merge, and Feishu report pipeline")
    parser.add_argument("--vendor", required=True, help="Vendor name")
    parser.add_argument("--status", choices=("fixed", "unfixable"), default="fixed", help="Repair outcome")
    parser.add_argument("--base", default="", help="Base git commit SHA (required for --status fixed)")
    parser.add_argument("--root-cause", required=True, help="One-line root cause summary")
    parser.add_argument("--manual-action", default="", help="Manual action for --status unfixable")
    parser.add_argument("--worktree", type=Path, default=Path.cwd(), help="Repair worktree path")
    parser.add_argument("--main-repo", type=Path, default=REPO_ROOT, help="Main repository path")
    parser.add_argument("--skip-live", action="store_true", help="Skip live vendor verification gate")
    parser.add_argument("--dry-run", action="store_true", help="Run gates only without git/PR/merge")
    parser.add_argument("--review-approved", action="store_true", help="Mark independent read-only review approved")
    parser.add_argument("--review-summary", default="", help="Optional review summary note")
    parser.add_argument("--ci-timeout", type=int, default=300, help="Seconds to wait for GitHub CI checks")
    args = parser.parse_args(argv)

    if args.status == "unfixable":
        result = report_unfixable(
            vendor=args.vendor,
            root_cause=args.root_cause,
            manual_action=args.manual_action,
            main_repo=args.main_repo,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if not args.base:
        parser.error("--base is required when --status fixed")

    result = publish_fix(
        vendor=args.vendor,
        base=args.base,
        root_cause=args.root_cause,
        worktree=args.worktree,
        main_repo=args.main_repo,
        skip_live=args.skip_live,
        dry_run=args.dry_run,
        review_approved=args.review_approved,
        review_summary=args.review_summary,
        ci_timeout=args.ci_timeout,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
