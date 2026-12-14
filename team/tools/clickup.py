#!/usr/bin/env python3
"""ClickUp: read a ticket, comment on it, move it; find, read and write Docs.

    python3 clickup.py task <ticket>                  the ticket: title, status, description, checklists,
                                                     subtasks, attachments and comments
    python3 clickup.py attachments <ticket>           download its attachments to data/uploads/clickup-<id>/
                                                     (read them with files.py)
    python3 clickup.py comment <ticket> "<text>"      add a comment (Markdown is fine)
    python3 clickup.py status <ticket> ["<status>"]   move it to a status; without one, list the statuses it can take

    python3 clickup.py docs ["<words>"]               the workspace's Docs (names matching the words), with links
    python3 clickup.py doc <doc>                      a Doc: every page, as Markdown, in order
    python3 clickup.py doc <doc> --list               just its page names and IDs
    python3 clickup.py page <doc> <page>              one page (its ID, or its link)
    python3 clickup.py write <doc> "<title>" <file>   add a page to a Doc from a Markdown file
            [--parent <page>]                         … as a sub-page
    python3 clickup.py write <doc> --page <page> <file> [--append]
                                                      replace a page's content (or add to its end)
    python3 clickup.py new-doc "<name>" [<file>]      a new Doc in the workspace, its first page from the file

    python3 clickup.py whoami                         check the connection

A ticket is its link (https://app.clickup.com/t/86c2xk1ab), its ID (86c2xk1ab, #86c2xk1ab, CU-86c2xk1ab) or a
custom ID (ENG-42, with the link that has the workspace ID in it). Put it in the task's `ticket:` field and Hive
comments on it (and moves it, if the lead turned that on) as the task moves. Needs ClickUp connected in Settings →
Integrations. Standard library only.

A Doc is its link (https://app.clickup.com/9012/v/dc/8cmy2-142/8cmy2-302, which may point at one page, or a shared
doc.clickup.com link) or its ID (8cmy2-142). With a bare ID, the workspace is the token's only one, or the one in
CLICKUP_WORKSPACE / --workspace <id>.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from connlib import ConnectorError, quote, request, require, run  # noqa: E402

API = "https://api.clickup.com/api/v2"
API3 = "https://api.clickup.com/api/v3"
DOC_LINK = re.compile(r"https?://(?:app|doc)\.clickup\.com/(\d+)/(?:v/dc|d(?:/h)?)/([A-Za-z0-9]+-\d+)(?:/(?:[A-Za-z0-9]+/)?([A-Za-z0-9]+-\d+))?")


def parse(ticket: str) -> tuple[str, str]:
    """(task id, query string for custom IDs) from a link or an ID."""
    ticket = ticket.strip()
    if DOC_LINK.search(ticket):
        raise ConnectorError(f"{ticket} is a ClickUp Doc, not a ticket. Read it with: clickup.py doc <link>")
    m = re.search(r"app\.clickup\.com/t/(?:(\d+)/)?([A-Za-z0-9_-]+)", ticket)
    if m:
        team, tid = m.group(1), m.group(2)
        return (tid, f"?custom_task_ids=true&team_id={team}") if team else (tid, "")
    tid = re.sub(r"^(#|CU-)", "", ticket, flags=re.I)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", tid):
        raise ConnectorError(f"Not a ClickUp ticket: {ticket}. Use its link or ID.")
    return tid, ""


def call(method: str, path: str, body=None, what: str = "ClickUp"):
    cfg = require("clickup")
    return request(method, f"{API}{path}", {"Authorization": cfg["token"]}, body, what=what)


def call3(method: str, path: str, body=None, what: str = "ClickUp"):
    cfg = require("clickup")
    return request(method, f"{API3}{path}", {"Authorization": cfg["token"]}, body, what=what)


def when(ms) -> str:
    try:
        return dt.datetime.fromtimestamp(int(ms) / 1000).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return ""


def get_task(ticket: str) -> tuple[dict, str, str]:
    tid, q = parse(ticket)
    sep = "&" if q else "?"
    task = call("GET", f"/task/{quote(tid)}{q}{sep}include_subtasks=true&include_markdown_description=true",
                what=f"ClickUp ticket {ticket}")
    return task, task.get("id", tid), ""


def cmd_task(args: list[str]) -> int:
    if not args:
        raise ConnectorError("Usage: clickup.py task <ticket>")
    t, tid, _ = get_task(args[0])
    people = ", ".join(a.get("username") or a.get("email", "") for a in t.get("assignees") or [])
    print(f"# {t.get('name')}  ({t.get('custom_id') or t.get('id')})")
    print(f"Status: {(t.get('status') or {}).get('status', '')} · List: {(t.get('list') or {}).get('name', '')}"
          f" · Priority: {((t.get('priority') or {}) or {}).get('priority', 'none')}"
          + (f" · Assignees: {people}" if people else "") + (f" · Due: {when(t.get('due_date'))}" if t.get("due_date") else ""))
    print(f"Link: {t.get('url')}")
    tags = ", ".join(x.get("name", "") for x in t.get("tags") or [])
    if tags:
        print(f"Tags: {tags}")
    for f in t.get("custom_fields") or []:
        if f.get("value") not in (None, "", []):
            print(f"{f.get('name')}: {f.get('value')}")
    print("\n## Description\n")
    description = (t.get("markdown_description") or t.get("text_content") or t.get("description") or "(none)").strip()
    print(description)
    linked = list(dict.fromkeys(m.group(0) for m in DOC_LINK.finditer(description)))
    if linked:
        print("\n## Linked ClickUp Docs (read them with: clickup.py doc <link>)")
        for link in linked:
            print(f"- {link}")
    for cl in t.get("checklists") or []:
        print(f"\n## Checklist: {cl.get('name')}")
        for item in cl.get("items") or []:
            print(f"- [{'x' if item.get('resolved') else ' '}] {item.get('name')}")
    if t.get("subtasks"):
        print("\n## Subtasks")
        for s in t["subtasks"]:
            print(f"- {s.get('name')} ({(s.get('status') or {}).get('status', '')}) {s.get('url', '')}")
    if t.get("attachments"):
        print("\n## Attachments (download them with: clickup.py attachments " + tid + ")")
        for a in t["attachments"]:
            print(f"- {a.get('title')} {a.get('url', '')}")
    comments = call("GET", f"/task/{quote(tid)}/comment", what="ClickUp comments").get("comments") or []
    if comments:
        print("\n## Comments (oldest first)")
        for c in reversed(comments):
            who = (c.get("user") or {}).get("username", "")
            print(f"\n**{who}**, {when(c.get('date'))}:\n{(c.get('comment_text') or '').strip()}")
    return 0


def cmd_attachments(args: list[str]) -> int:
    if not args:
        raise ConnectorError("Usage: clickup.py attachments <ticket>")
    from tasklib import DATA
    t, tid, _ = get_task(args[0])
    files = t.get("attachments") or []
    if not files:
        print("This ticket has no attachments.")
        return 0
    folder = DATA / "uploads" / f"clickup-{tid}"
    folder.mkdir(parents=True, exist_ok=True)
    for a in files:
        name = re.sub(r"[^\w.\- ]+", "_", a.get("title") or a.get("id", "file"))
        data = request("GET", a["url"], raw=True, what=f"attachment {name}")
        (folder / name).write_bytes(data)
        print(folder / name)
    return 0


def cmd_comment(args: list[str]) -> int:
    if len(args) < 2:
        raise ConnectorError('Usage: clickup.py comment <ticket> "<text>"')
    _, tid, _ = get_task(args[0])
    call("POST", f"/task/{quote(tid)}/comment", {"comment_text": args[1], "notify_all": False}, "ClickUp comment")
    print("Comment added.")
    return 0


def statuses(task: dict) -> list[str]:
    lid = (task.get("list") or {}).get("id")
    lst = call("GET", f"/list/{lid}", what="ClickUp list") if lid else {}
    return [s.get("status", "") for s in lst.get("statuses") or []]


def move(ticket: str, status: str) -> str:
    t, tid, _ = get_task(ticket)
    names = statuses(t)
    match = next((s for s in names if s.lower() == status.lower()), None)
    if not match:
        raise ConnectorError(f"ClickUp has no status {status!r} in this ticket's list. It can be: " + ", ".join(names))
    call("PUT", f"/task/{quote(tid)}", {"status": match}, "ClickUp status")
    return match


def cmd_status(args: list[str]) -> int:
    if not args:
        raise ConnectorError('Usage: clickup.py status <ticket> ["<status>"]')
    if len(args) == 1:
        t, _, _ = get_task(args[0])
        print(f"Now: {(t.get('status') or {}).get('status', '')}\nIt can be: " + ", ".join(statuses(t)))
        return 0
    print(f"Moved to {move(args[0], args[1])}.")
    return 0


# ---- Docs (API v3) ---------------------------------------------------------------------------------------------

def workspaces() -> list[dict]:
    return call("GET", "/team", what="ClickUp workspaces").get("teams") or []


def workspace(given: str = "") -> str:
    """The workspace ID: the one given, the environment's, or the token's only workspace."""
    ws = given or os.environ.get("CLICKUP_WORKSPACE", "")
    if ws:
        return ws
    teams = workspaces()
    if len(teams) == 1:
        return str(teams[0]["id"])
    if not teams:
        raise ConnectorError("This ClickUp token can't see any workspace.")
    raise ConnectorError("This token sees several ClickUp workspaces ("
                         + ", ".join(f"{t.get('name')}: {t.get('id')}" for t in teams)
                         + "). Use the Doc's link, or add --workspace <id>.")


def parse_doc(doc: str, ws: str = "") -> tuple[str, str, str]:
    """(workspace, doc id, page id or "") from a Doc link or ID."""
    doc = doc.strip()
    m = DOC_LINK.search(doc)
    if m:
        return m.group(1), m.group(2), m.group(3) or ""
    if not re.fullmatch(r"[A-Za-z0-9]+-\d+", doc):
        raise ConnectorError(f"Not a ClickUp Doc: {doc}. Use its link (app.clickup.com/<workspace>/v/dc/…) or ID.")
    return workspace(ws), doc, ""


def page_id(page: str) -> str:
    m = DOC_LINK.search(page)
    if m and m.group(3):
        return m.group(3)
    if not re.fullmatch(r"[A-Za-z0-9]+-\d+", page.strip()):
        raise ConnectorError(f"Not a page of a ClickUp Doc: {page}. Use its link or ID (see `clickup.py doc <doc> --list`).")
    return page.strip()


def doc_url(ws: str, did: str, pid: str = "") -> str:
    return f"https://app.clickup.com/{ws}/v/dc/{did}" + (f"/{pid}" if pid else "")


def options(args: list[str], flags: tuple[str, ...], values: tuple[str, ...]) -> tuple[list[str], dict]:
    """Positional arguments and --options."""
    rest, opts, i = [], {}, 0
    while i < len(args):
        a = args[i]
        if a in values and i + 1 < len(args):
            opts[a] = args[i + 1]
            i += 2
            continue
        if a in flags:
            opts[a] = True
        else:
            rest.append(a)
        i += 1
    return rest, opts


def read_file(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as e:
        raise ConnectorError(f"Can't read {path}: {e.strerror}.") from None


def flatten(pages: list, depth: int = 0):
    for p in pages or []:
        yield depth, p
        yield from flatten(p.get("pages"), depth + 1)


def cmd_docs(args: list[str]) -> int:
    args, opts = options(args, (), ("--workspace",))
    ws = workspace(opts.get("--workspace", ""))
    words = " ".join(args).lower().split()
    found, cursor = [], ""
    for _ in range(20):                                    # 20 pages of results at most
        got = call3("GET", f"/workspaces/{quote(ws)}/docs?limit=100" + (f"&cursor={quote(cursor)}" if cursor else ""),
                    what="ClickUp Docs")
        for d in got.get("docs") or []:
            if d.get("deleted") or d.get("archived"):
                continue
            if all(w in (d.get("name") or "").lower() for w in words):
                found.append(d)
        cursor = got.get("next_cursor") or ""
        if not cursor:
            break
    if not found:
        print("No Doc" + (f" named like {' '.join(args)!r}" if words else "") + " in this workspace.")
        return 0
    for d in sorted(found, key=lambda d: -int(d.get("date_updated") or 0)):
        print(f"- {d.get('name') or '(untitled)'}  {doc_url(ws, d['id'])}"
              + (f"  (updated {when(d.get('date_updated'))})" if d.get("date_updated") else ""))
    return 0


def pages_of(ws: str, did: str, content: bool = True) -> list:
    if content:
        return call3("GET", f"/workspaces/{quote(ws)}/docs/{quote(did)}/pages?max_page_depth=-1&content_format=text%2Fmd",
                     what=f"ClickUp Doc {did}") or []
    return call3("GET", f"/workspaces/{quote(ws)}/docs/{quote(did)}/page_listing?max_page_depth=-1",
                 what=f"ClickUp Doc {did}") or []


def print_page(p: dict, depth: int = 0) -> None:
    print(f"\n{'#' * min(depth + 2, 6)} {p.get('name') or '(untitled)'}  [page {p.get('id')}]")
    if p.get("sub_title"):
        print(f"_{p['sub_title']}_")
    print()
    print((p.get("content") or "(empty)").strip())


def cmd_doc(args: list[str]) -> int:
    args, opts = options(args, ("--list",), ("--workspace",))
    if not args:
        raise ConnectorError("Usage: clickup.py doc <doc> [--list]")
    ws, did, pid = parse_doc(args[0], opts.get("--workspace", ""))
    if pid and not opts.get("--list"):
        return show_page(ws, did, pid)
    meta = call3("GET", f"/workspaces/{quote(ws)}/docs/{quote(did)}", what=f"ClickUp Doc {did}")
    print(f"# {meta.get('name') or '(untitled)'}\nLink: {doc_url(ws, did)}")
    pages = pages_of(ws, did, content=not opts.get("--list"))
    if isinstance(pages, dict):
        pages = pages.get("pages") or []
    if opts.get("--list"):
        print()
        for depth, p in flatten(pages):
            print(f"{'  ' * depth}- {p.get('name') or '(untitled)'}  [page {p.get('id')}]")
        return 0
    for depth, p in flatten(pages):
        print_page(p, depth)
    return 0


def show_page(ws: str, did: str, pid: str) -> int:
    p = call3("GET", f"/workspaces/{quote(ws)}/docs/{quote(did)}/pages/{quote(pid)}?content_format=text%2Fmd",
              what=f"ClickUp page {pid}")
    print(f"Link: {doc_url(ws, did, pid)}")
    print_page(p, -1)
    return 0


def cmd_page(args: list[str]) -> int:
    args, opts = options(args, (), ("--workspace",))
    if not args:
        raise ConnectorError("Usage: clickup.py page <doc> <page>")
    ws, did, pid = parse_doc(args[0], opts.get("--workspace", ""))
    if len(args) > 1:
        pid = page_id(args[1])
    if not pid:
        raise ConnectorError("Which page? Give its ID or link (see `clickup.py doc <doc> --list`).")
    return show_page(ws, did, pid)


def cmd_write(args: list[str]) -> int:
    args, opts = options(args, ("--append",), ("--page", "--parent", "--workspace"))
    usage = ('Usage: clickup.py write <doc> "<title>" <file> [--parent <page>]   (a new page)\n'
             '       clickup.py write <doc> --page <page> <file> [--append]    (replace a page, or add to it)')
    if not args:
        raise ConnectorError(usage)
    ws, did, linked = parse_doc(args[0], opts.get("--workspace", ""))
    base = f"/workspaces/{quote(ws)}/docs/{quote(did)}/pages"
    if "--page" in opts:
        if len(args) < 2:
            raise ConnectorError(usage)
        pid = page_id(opts["--page"])
        call3("PUT", f"{base}/{quote(pid)}", {"content": read_file(args[1]), "content_format": "text/md",
                                                "content_edit_mode": "append" if opts.get("--append") else "replace"},
              f"ClickUp page {pid}")
        print(("Added to" if opts.get("--append") else "Replaced") + f" the page: {doc_url(ws, did, pid)}")
        return 0
    if len(args) < 3:
        raise ConnectorError(usage)
    body = {"name": args[1], "content": read_file(args[2]), "content_format": "text/md"}
    if opts.get("--parent"):
        body["parent_page_id"] = page_id(opts["--parent"])
    p = call3("POST", base, body, "ClickUp new page")
    print(f"Page added: {doc_url(ws, did, p.get('id', ''))}")
    return 0


def cmd_new_doc(args: list[str]) -> int:
    args, opts = options(args, (), ("--workspace",))
    if not args:
        raise ConnectorError('Usage: clickup.py new-doc "<name>" [<file>]')
    ws = workspace(opts.get("--workspace", ""))
    d = call3("POST", f"/workspaces/{quote(ws)}/docs", {"name": args[0], "create_page": len(args) < 2},
              "ClickUp new Doc")
    did = d.get("id", "")
    if len(args) > 1:
        call3("POST", f"/workspaces/{quote(ws)}/docs/{quote(did)}/pages",
              {"name": args[0], "content": read_file(args[1]), "content_format": "text/md"}, "ClickUp new page")
    print(f"Doc created: {doc_url(ws, did)}")
    return 0


def cmd_whoami(_args: list[str]) -> int:
    u = call("GET", "/user").get("user") or {}
    teams = call("GET", "/team").get("teams") or []
    print(f"Connected as {u.get('username', '')} ({u.get('email', '')})"
          + (f" · workspaces: {', '.join(t.get('name', '') for t in teams)}" if teams else ""))
    return 0


def comment(ticket: str, text: str) -> None:
    """For the task sync (tickets.py)."""
    _, tid, _ = get_task(ticket)
    call("POST", f"/task/{quote(tid)}/comment", {"comment_text": text, "notify_all": False}, "ClickUp comment")


def main(argv: list[str]) -> int:
    commands = {"task": cmd_task, "attachments": cmd_attachments, "comment": cmd_comment, "status": cmd_status,
                "whoami": cmd_whoami, "docs": cmd_docs, "doc": cmd_doc, "page": cmd_page, "write": cmd_write,
                "new-doc": cmd_new_doc}
    if not argv or argv[0] not in commands:
        print(__doc__)
        return 0 if not argv else 1
    return commands[argv[0]](argv[1:])


if __name__ == "__main__":
    run(main)
