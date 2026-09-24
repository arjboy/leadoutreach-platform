"""Shared project flows used by the Projects page, the top-bar switcher, the palette and the wizard."""
from __future__ import annotations

from typing import Any

from .project_dialogs import DeleteProjectDialog, ProjectDialog


def describe_move(res: dict[str, int], target: str) -> str:
    parts = [f"Moved {res.get('moved', 0):,}"]
    if res.get("merged"):
        parts.append(f"{res['merged']:,} merged into existing leads")
    if res.get("unchanged"):
        parts.append(f"{res['unchanged']:,} already in {target}")
    if res.get("missing"):
        parts.append(f"{res['missing']:,} no longer exist")
    msg = ", ".join(parts)
    return msg if res.get("merged") or res.get("unchanged") or res.get("missing") else f"{msg} to {target}"


def describe_copy(res: dict[str, int], target: str) -> str:
    n = res.get("copied", 0)
    msg = f"Copied {n:,} to {target}"
    if res.get("duplicates"):
        msg += f", {res['duplicates']:,} already there"
    return msg


def new_project(ctx, parent=None, activate: bool = True) -> int | None:
    """Show the New project dialog. Returns the new id (and makes it active when ``activate``)."""
    pid = ProjectDialog.run(parent or ctx.window, ctx)
    if pid is None:
        return None
    ctx.projects_changed()
    if activate:
        ctx.set_active_project(pid)
    pr = ctx.repo.get_project(pid)
    ctx.toast(f"Created project {pr['name']}", "success")
    return pid


def edit_project(ctx, parent, project_id: int) -> bool:
    pr = ctx.repo.get_project(project_id)
    if pr is None:
        return False
    pid = ProjectDialog.run(parent or ctx.window, ctx, pr)
    if pid is None:
        return False
    ctx.projects_changed()
    ctx.leadsChanged.emit()   # names/colours appear in the leads table
    ctx.toast("Project updated", "success")
    return True


def set_archived(ctx, project_id: int, archived: bool) -> None:
    pr = ctx.repo.get_project(project_id)
    if pr is None:
        return
    (ctx.repo.archive_project if archived else ctx.repo.unarchive_project)(project_id)
    ctx.projects_changed()
    ctx.toast(f"Archived {pr['name']}" if archived else f"Restored {pr['name']}", "success",
              action=None if archived else ("Open", lambda: open_project(ctx, project_id)))


def open_project(ctx, project_id: int, page: str = "leads") -> None:
    ctx.set_active_project(project_id)
    ctx.navigate(page)


def delete_project(ctx, parent, project_id: int, choice: tuple[str, Any] | None = None) -> bool:
    """Confirm and delete. ``choice`` = ("move", target_id) | ("delete", None) skips the dialog (tests)."""
    pr = ctx.repo.get_project(project_id)
    if pr is None:
        return False
    parent = parent or ctx.window
    if choice is None:
        if int(pr["lead_count"]) == 0:
            from .widgets import ConfirmDialog
            if not ConfirmDialog.ask(parent, f"Delete {pr['name']}?",
                                     "The project is empty. Its search history is removed too.", "Delete",
                                     danger=True):
                return False
            choice = ("delete", None)
        else:
            choice = DeleteProjectDialog.ask(parent, ctx, pr)
            if choice is None:
                return False
    mode, target = choice
    name, n = pr["name"], int(pr["lead_count"])

    def work() -> None:
        if mode == "move":
            ctx.repo.delete_project(project_id, move_to=target)
        else:
            ctx.repo.delete_project(project_id, delete_leads=True)

    def done(_r) -> None:
        ctx.projects_changed()
        ctx.leadsChanged.emit()
        if mode == "move":
            dest = ctx.repo.get_project(target)
            ctx.toast(f"Deleted {name}. {n:,} lead{'s' if n != 1 else ''} moved to {dest['name'] if dest else 'another project'}",
                      "success", timeout=6000)
        else:
            ctx.toast(f"Deleted {name}" + (f" and {n:,} lead{'s' if n != 1 else ''}" if n else ""), "success")
    ctx.run(work, on_result=done)
    return True
