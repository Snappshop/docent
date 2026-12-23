"""Self-check for the rules, the GitLab fence and the auth guard. Run: python -m tests.test_docent_mcp"""

import asyncio
import os
import urllib.error
from datetime import datetime

os.environ["DOCENT_ACCESS"] = (
    '{"alice": ["demo/review-test", "demo/other"],'
    ' "bob.mm": {"gitlab": "bob", "telegram": 111, "bale": "222", "projects": ["demo/other"]},'
    ' "@scheduler": ["demo/review-test"]}'
)
os.environ["DOCENT_MCP_TOKEN"] = "t" * 40
# A non-default working calendar on purpose: proves it is configurable and exercises a half-hour UTC offset.
os.environ["DOCENT_TIMEZONE"] = "Asia/Tehran"
os.environ["DOCENT_WORKDAYS"] = "sat,sun,mon,tue,wed"

from docent_mcp import gitlab, people, policy  # noqa: E402

T = policy.TIMEZONE


def test_working_hours():
    # Saturday 10:00 -> Saturday 15:30 = 5.5h
    assert policy.working_hours_between(datetime(2026, 10, 10, 10, tzinfo=T), datetime(2026, 10, 10, 15, 30, tzinfo=T)) == 5.5
    # Wednesday 16:00 -> Saturday 10:00 skips Thu/Fri: 1h + 1h
    assert policy.working_hours_between(datetime(2026, 10, 14, 16, tzinfo=T), datetime(2026, 10, 17, 10, tzinfo=T)) == 2.0
    # Outside work hours only
    assert policy.working_hours_between(datetime(2026, 10, 10, 18, tzinfo=T), datetime(2026, 10, 11, 8, tzinfo=T)) == 0.0


def test_lanes():
    assert policy.sla_hours([]) == policy.LANES[policy.DEFAULT_LANE]["sla_hours"]
    assert policy.sla_hours(["lane::light", "bug"]) == 4
    s = policy.suggest_lane(["lane::light"], ["app/db/migrations/001_add.py"], 10)
    assert s["suggested"] == "lane::sensitive" and s["mismatch"]
    s = policy.suggest_lane(["lane::sensitive"], ["README.md"], 3)
    assert s["suggested"] == "lane::light" and not s["mismatch"]  # stricter than needed is fine
    s = policy.suggest_lane([], ["src/a.py"], 120)
    assert s["suggested"] == "lane::standard" and s["mismatch"]  # missing lane label
    assert not policy.suggest_lane(["lane::hotfix"], ["src/a.py"], 500)["mismatch"]


def test_estimate_and_bots():
    def f(path, added, removed=0):
        return {"path": path, "added": added, "removed": removed}
    assert policy.estimated_review_minutes([]) == policy.MIN_REVIEW_MINUTES
    assert policy.estimated_review_minutes([f("src/a.py", 301)]) == 16
    assert policy.estimated_review_minutes([f("src/a.py", 100, 400)]) == 10  # removed lines are skimmed
    assert policy.estimated_review_minutes([f("src/a.py", 20), f("package-lock.json", 5000),
                                            f("uv.lock", 900), f("web/app.min.js", 3000)]) == 2
    assert policy.is_bot("project_42_bot_abc") and not policy.is_bot("alice")


def _raises(fn, *args):
    try:
        fn(*args)
    except PermissionError:
        return True
    return False


def test_usernames():
    assert people.PLATFORM == "mattermost"  # the default
    assert people.GITLAB_USERNAME == {"alice": "alice", "bob.mm": "bob"}
    assert people.person_of("bob") == people.person_of("BOB") == "bob.mm"
    assert people.person_of("mallory") is None
    assert people.ACCESS["bob.mm"] == ["demo/other"]


def test_platform_identities():
    # Mattermost: the name unless "mattermost" says otherwise; Telegram/Bale: only an explicit numeric ID.
    assert people.chat_id("alice", "mattermost") == "alice" and people.chat_id("bob.mm", "mattermost") == "bob.mm"
    assert people.chat_id("bob.mm", "telegram") == "111" and people.chat_id("bob.mm", "bale") == "222"
    assert people.chat_id("alice", "telegram") is None and people.chat_id("@scheduler") is None
    assert people.chat_id("mallory") is None
    assert people.mention("bob.mm") == "@bob.mm" and people.mention(None) is None
    assert people.recipients() == {"alice", "bob.mm"}
    real = people.PLATFORM
    try:
        people.PLATFORM = "telegram"  # no usernames known on Telegram: mention by name, DM only people with an ID
        assert people.mention("bob.mm") == "bob.mm" and people.recipients() == {"bob.mm"}
    finally:
        people.PLATFORM = real


def test_chat_formatting():
    from docent_mcp.notify import TelegramBot, to_html, to_plain

    text = ("👀 **@alice** wants your eyes on this one\n**[Fix <b> & co](https://git/x?a=1&b=2)** · `g/r!1`\n\n"
            "> 🤖 Adds x.\n💬 _Want the 30-second version? Just say “summarize g/my_repo!1”_")
    assert to_html(text) == (
        "👀 <b>@alice</b> wants your eyes on this one\n"
        '<b><a href="https://git/x?a=1&amp;b=2">Fix &lt;b&gt; &amp; co</a></b> · <code>g/r!1</code>\n\n'
        "<blockquote>🤖 Adds x.</blockquote>\n"
        "💬 _Want the 30-second version? Just say “summarize g/my_repo!1”_")  # inner "_": left as text, not broken
    assert to_html("_plus 3 more_ · **9.5h**") == "<i>plus 3 more</i> · <b>9.5h</b>"
    assert to_plain(text).splitlines()[:2] == ["👀 @alice wants your eyes on this one",
                                               "Fix <b> & co (https://git/x?a=1&b=2) · g/r!1"]

    sent = []

    def bot(platform, formatted, fail_formatted=False):
        b = TelegramBot("https://api.example", "TOKEN", platform, formatted)

        def send(body):
            sent.append(body)
            if fail_formatted and "parse_mode" in body:
                raise RuntimeError(f"{platform} 400: Bad Request: can't parse entities")
        b._send = send
        return b

    bot("telegram", True).dm("bob.mm", "**hi**")
    assert sent[-1] == {"chat_id": "111", "text": "<b>hi</b>", "parse_mode": "HTML",
                        "link_preview_options": {"is_disabled": True}}
    bot("bale", False).dm("bob.mm", "**hi** [x](u)")
    assert sent[-1] == {"chat_id": "222", "text": "hi x (u)"}  # Bale: plain text
    bot("telegram", True, fail_formatted=True).dm("bob.mm", "**hi**")
    assert sent[-1] == {"chat_id": "111", "text": "hi"}  # formatting rejected: falls back to plain text
    try:
        bot("telegram", True).dm("alice", "x")  # no Telegram ID in access
        raise AssertionError("expected LookupError")
    except LookupError:
        pass


def test_project_fence():
    assert people.PROJECTS == ["demo/other", "demo/review-test"]
    assert gitlab.mr_path("demo/other", "7", ["demo/other"]) == "projects/demo%2Fother/merge_requests/7"
    for bad in ("demo/review-test", "demo/other/../x", ""):
        assert _raises(gitlab.check_project, bad, ["demo/other"]), f"{bad!r} passed the project fence"


def test_caller_access():
    from docent_mcp.server import authorize, sign

    assert authorize("bob.mm", sign("bob.mm")) == ["demo/other"]
    assert authorize("@scheduler", sign("@scheduler")) == ["demo/review-test"]
    assert _raises(authorize, "alice", sign("bob.mm"))   # someone else's proof
    assert _raises(authorize, "alice", "")             # model-supplied caller, no proof
    assert _raises(authorize, "mallory", sign("mallory"))  # signed but not granted anything
    assert _raises(authorize, "", sign(""))


def test_token_guard():
    from docent_mcp.server import require_token

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    def status(path, headers):
        sent = []

        async def send(message):
            sent.append(message)

        async def receive():
            return {"type": "http.request", "body": b""}

        scope = {"type": "http", "path": path, "headers": headers, "method": "POST"}
        asyncio.run(require_token(app, "s" * 40)(scope, receive, send))
        return sent[0]["status"]

    assert status("/mcp", []) == 401
    assert status("/mcp", [(b"authorization", b"Bearer wrong")]) == 401
    assert status("/mcp", [(b"authorization", b"Bearer " + b"s" * 40)]) == 200
    assert status("/healthz", []) == 200


def test_note_events():
    from docent_mcp.server import note_event

    assert note_event("requested review from @bob", "alice") == ("review_requested", ["bob"])
    assert note_event("requested review from @bob, @b.c, and @d-e", "z") == ("review_requested", ["bob", "b.c", "d-e"])
    assert note_event("requested review from @bob and removed review request for @bob", "z") == ("review_requested", ["bob"])
    assert note_event("assigned to @bob and unassigned @bob", "z") == ("assigned", ["bob"])
    assert note_event("reassigned to @bob.", "z") == ("assigned", ["bob"])
    assert note_event("approved this merge request", "alice") == ("approved", ["alice"])
    assert note_event("reset approvals from @bob and @b.c by pushing to the branch", "alice") == \
        ("approval_reset", ["bob", "b.c"])
    assert note_event("reset approvals from @bob, @b, and @c by pushing to the branch", "z") == \
        ("approval_reset", ["bob", "b", "c"])
    assert note_event("unassigned @bob", "z") == (None, [])
    assert note_event("added 1 commit", "z") == (None, [])
    assert note_event("marked this merge request as **ready**", "z") == ("ready", [])
    assert note_event("unmarked as a **Work In Progress**", "z") == ("ready", [])
    assert note_event("marked this merge request as **draft**", "z") == (None, [])


def test_draft_events():
    from datetime import timedelta, timezone

    from docent_mcp import server

    now = datetime.now(timezone.utc)
    new = (now - timedelta(minutes=1)).isoformat()

    def mr(iid, draft):
        return {"iid": iid, "title": "T", "web_url": f"https://git/demo/other/{iid}", "state": "opened", "draft": draft,
                "author": {"username": "alice"}, "references": {"full": f"demo/other!{iid}"}, "labels": [],
                "created_at": new, "description": "", "source_branch": "f", "target_branch": "main",
                "assignees": [{"username": "bob"}, {"username": "alice"}]}
    mrs = {1: mr(1, True), 2: mr(2, False)}
    notes = {  # !1 is still a draft; !2 was just marked ready (and bob was also made reviewer and assignee)
        1: [{"id": 11, "system": True, "created_at": new, "author": {"username": "alice"}, "body": "requested review from @bob"}],
        2: [{"id": 23, "system": True, "created_at": new, "author": {"username": "alice"},
             "body": "marked this merge request as **ready**"},
            {"id": 22, "system": True, "created_at": new, "author": {"username": "alice"}, "body": "assigned to @bob"},
            {"id": 21, "system": True, "created_at": new, "author": {"username": "alice"}, "body": "requested review from @bob"}],
    }
    real = gitlab.get_all, gitlab.get

    def get_all(path, **q):
        return list(mrs.values()) if path == "merge_requests" else []

    def get(path, **q):
        iid = int(path.split("/")[3])
        if path.endswith("/notes"):
            return notes[iid], {}
        if path.endswith("/reviewers"):
            return [{"user": {"username": "bob"}, "state": "unreviewed"}], {}
        return mrs[iid], {}

    gitlab.get_all, gitlab.get = get_all, get
    try:
        events = server.mr_events(now - timedelta(minutes=10))
    finally:
        gitlab.get_all, gitlab.get = real
    # Draft: nothing. Ready: one DM to bob (reviewer + assignee, merged), none to alice (the author).
    assert [(e["ref"], e["kind"], e["to"]) for e in events] == [("demo/other!2", "ready", "bob.mm")], events
    from docent_mcp.notify import message
    assert message(events[0]).startswith("🚀 **@alice** took this out of draft, it's ready for your review\n"
                                          "**[T](https://git/demo/other/2)** · `demo/other!2`")


def test_strip_template():
    from docent_mcp.notify import clean
    from docent_mcp.server import strip_template

    template = (  # a typical MR template, left unfilled
        "## What does this MR do?\n<!-- Briefly describe what this MR is about. Adding screenshots are appreciated -->\n\n"
        "## Jira Task Link(s)\n<!-- Include the link(s) in Jira this MR is related to -->\n\n"
        "## Checklist\n<!--- Put an `x` in all the boxes that apply. -->\n- [ ] Tests added\n- [ ] Docs updated\n"
        "<!--- If your change requires a migration, mention it"
    )
    assert strip_template(template) == ""
    filled = template.replace("<!-- Briefly", "Adds a price lookup.\n<!-- Briefly").replace("- [ ] Tests", "- [x] Tests")
    assert strip_template(filled) == "## What does this MR do?\nAdds a price lookup.\n\n## Checklist\n- [x] Tests added"
    assert strip_template(None) == ""

    assert clean("# What does this MR do?\n<b>", 50) == "What does this MR do? <b>"  # no giant heading
    for text in ("> quoted", "- item", "* item", "## deep"):
        assert clean(text, 50)[0] not in "#>-*", text


def test_mr_events():
    from datetime import timedelta, timezone

    from docent_mcp import server

    now = datetime.now(timezone.utc)
    old, new = (now - timedelta(minutes=30)).isoformat(), (now - timedelta(minutes=1)).isoformat()
    def mr(project):
        return {"iid": 3, "title": "Add [x](evil)", "web_url": f"https://git/{project}/3", "state": "opened",
                "author": {"username": "alice"}, "references": {"full": f"{project}!3"}, "labels": ["lane::light"],
                "created_at": old, "description": "Adds x.\n\n![img](http://t) see [docs](http://d)",
                "source_branch": "f", "target_branch": "main", "head_pipeline": {"status": "success"}}
    calls = []
    notes = [  # newest first, like the API with sort=desc
        {"id": 10, "system": True, "created_at": new, "author": {"username": "alice"},
         "body": "reset approvals from @bob by pushing to the branch"},
        {"id": 9, "system": True, "created_at": new, "author": {"username": "alice"},
         "body": "requested review from @bob and @mallory"},
        {"id": 8, "system": True, "created_at": new, "author": {"username": "bob"}, "body": "approved this merge request"},
        {"id": 7, "system": False, "created_at": new, "author": {"username": "bob"}, "body": "assigned to @alice"},
        {"id": 6, "system": True, "created_at": new, "author": {"username": "alice"}, "body": "assigned to @alice"},
        {"id": 5, "system": True, "created_at": old, "author": {"username": "alice"}, "body": "requested review from @bob"},
    ]
    real = gitlab.get_all, gitlab.get
    # One instance-wide list; an MR in a project nobody was granted is ignored without fetching its notes.
    diffs = [{"new_path": "app/db/migrations/001.py", "old_path": "app/db/migrations/001.py", "diff": "+a\n+b\n-c"}]

    def get_all(path, **q):
        calls.append(path)
        if path == "merge_requests":
            return [mr("demo/other"), mr("demo/review-test"), mr("x/secret")]
        return diffs if path.endswith("/diffs") else []  # first-review notes: none yet

    def get(path, **q):
        calls.append(path)
        if path.endswith("/notes"):
            return notes, {}
        return ([], {}) if path.endswith("/reviewers") else (mr(path.split("/")[1].replace("%2F", "/")), {})

    gitlab.get_all, gitlab.get = get_all, get
    try:
        events = server.mr_events(now - timedelta(minutes=10))
    finally:
        gitlab.get_all, gitlab.get = real
    got = sorted((e["ref"], e["kind"], e["to"], e["by"]) for e in events)
    # GitLab "bob" is Mattermost "bob.mm" and only sees demo/other; mallory has no access;
    # bob's human comment tells the author; self-actions and old notes are skipped
    assert got == [
        ("demo/other!3", "approval_reset", "bob.mm", "@alice"),
        ("demo/other!3", "approved", "alice", "@bob.mm"),
        ("demo/other!3", "commented", "alice", "@bob.mm"),
        ("demo/other!3", "review_requested", "bob.mm", "@alice"),
        ("demo/review-test!3", "approved", "alice", "@bob.mm"),
        ("demo/review-test!3", "commented", "alice", "@bob.mm"),
    ], got
    assert not any("secret" in c for c in calls), calls  # nobody has access: not even its notes are read
    # Only the review request carries a brief (approvals don't); it's computed once per MR.
    request = next(e for e in events if e["kind"] == "review_requested")
    assert all(e["brief"] is None for e in events if e["kind"] in ("approved", "approval_reset"))
    reset = next(e for e in events if e["kind"] == "approval_reset")
    from docent_mcp.notify import message
    assert message(reset).startswith("🔄 **@alice** pushed new commits after your approval, so it was reset")
    b = request["brief"]
    assert (b["added"], b["removed"], b["files"], b["pipeline_status"]) == (2, 1, 1, "success")
    assert b["lane_check"]["suggested"] == "lane::sensitive" and b["lane_check"]["mismatch"]
    assert calls.count("projects/demo%2Fother/merge_requests/3") == 1

    # NOTIFY_SELF_USERS (testing): only listed people hear about their own actions.
    def own_events(users):
        gitlab.get_all, gitlab.get = get_all, get
        server.NOTIFY_SELF_USERS = users
        try:
            return sorted((e["ref"], e["kind"]) for e in server.mr_events(now - timedelta(minutes=10))
                          if e["to"] == "alice" and e["by"] == "@alice")
        finally:
            server.NOTIFY_SELF_USERS = set()
            gitlab.get_all, gitlab.get = real
    assert own_events({"alice"}) == [("demo/other!3", "assigned"), ("demo/review-test!3", "assigned")]
    assert own_events({"bob.mm"}) == []  # someone else listed: alice still isn't told about herself

    from docent_mcp.notify import message
    text = message(request)
    assert text.startswith("👀 **@alice** wants your eyes on this one\n**[Add (x)(evil)](https://git/demo/other/3)** · `demo/other!3`")
    assert "📏 **+2 −1** in 1 file · ⏱️ ~2 min review · 🟢 pipeline success" in text
    assert "maybe `lane::sensitive`?" in text and "summarize demo/other!3" in text
    assert text.count("](") == 1  # only the MR link: description/title can't inject links or images
    assert "Adds x" not in text and "\n>" not in text  # no description quote: the 🤖 summary reads it instead
    assert b["summary_input"]["description"].startswith("Adds x.")
    assert b["summary_input"]["files"] == ["app/db/migrations/001.py (+2 -1)"] and "+a" in b["summary_input"]["diff"]

    from docent_mcp import notify
    os.environ.pop("LLM_API_KEY", None)
    assert notify.summarize(b) is None  # no LLM configured: the DM still goes out, without a summary
    lines = message(request, "Adds x. Risk: the migration.").split("\n")
    assert lines[1].startswith("**[Add") and lines[3] == "> 🤖 Adds x. Risk: the migration." and lines[4] == ""

    from docent_mcp.notify import message
    from docent_mcp.notify import database_url
    assert database_url("postgresql+asyncpg://u:p@h/db") == "postgresql://u:p@h/db"
    assert database_url("postgres://u:p@h/db") == "postgres://u:p@h/db"

    assert message({**events[0], "title": "Add [x](evil)\n@channel"}).count("](") == 1


def test_due_and_slots():
    from datetime import timezone

    from docent_mcp.notify import due_slots

    # Wednesday 16:00 + 2 working hours -> Saturday 10:00 (Thu/Fri off)
    assert policy.add_working_hours(datetime(2026, 10, 14, 16, tzinfo=T), 2) == datetime(2026, 10, 17, 10, tzinfo=T)
    assert policy.add_working_hours(datetime(2026, 10, 10, 7, tzinfo=T), 4) == datetime(2026, 10, 10, 13, tzinfo=T)
    sat = lambda h: datetime(2026, 10, 10, h, 30, tzinfo=T).astimezone(timezone.utc)
    assert due_slots(sat(8)) == []
    assert due_slots(sat(9)) == [("digest", "digest:2026-10-10:9")]
    assert [s for _, s in due_slots(sat(15))] == ["digest:2026-10-10:9", "sla:2026-10-10:11", "sla:2026-10-10:15"]
    assert due_slots(sat(17)) == [] and due_slots(datetime(2026, 10, 15, 10, tzinfo=T)) == []  # after hours, Thursday


def test_digest_text():
    from docent_mcp.notify import digest, sla_nudge

    item = {"ref": "g/r!1", "url": "u", "title": "T", "roles": ["review"], "working_hours_waiting": 9.5,
            "sla_working_hours": 8, "sla_breached": True, "first_review_due_at": "2026-10-10T13:00:00+03:30",
            "estimated_review_minutes": 12}
    assert digest([]) is None  # nothing waiting: no message at all
    text = digest([item, {**item, "ref": "g/r!2", "sla_breached": False, "roles": ["assigned"]}])
    assert text.splitlines()[0] == "☀️ **Morning!** You've got **2 MRs** waiting · ⏱️ ~24 min in total"
    assert "- **[T](u)** · `g/r!1`\n  👀 to review · waiting 9.5h · 🔴 past 8h SLA · ⏱️ ~12 min" in text
    assert "📌 assigned · waiting 9.5h · ⏳ due Sat 13:00" in text
    assert sla_nudge(item) == ("⏰ **Friendly nudge**, this one's still waiting for a first review\n**[T](u)** · `g/r!1`\n"
                              "⏳ waiting **9.5h** (SLA 8h) · ⏱️ ~12 min")


def note(who, at, body="hm", system=False, **extra):
    return {"id": hash((who, at, body)) & 0xFFFF, "author": {"username": who}, "created_at": at, "updated_at": at,
            "body": body, "system": system, **extra}


def test_comment_events():
    from datetime import timedelta, timezone

    from docent_mcp import server
    from docent_mcp.notify import message

    now = datetime.now(timezone.utc)
    old, new = (now - timedelta(minutes=30)).isoformat(), (now - timedelta(minutes=1)).isoformat()
    mr = {"iid": 4, "title": "T", "web_url": "https://git/demo/other/4", "state": "opened", "author": {"username": "alice"},
          "references": {"full": "demo/other!4"}, "labels": [], "created_at": old}
    thread_start = note("bob", old, "SECRET why is this here?", type="DiscussionNote")
    alice_reply = note("alice", new, "SECRET because", type="DiscussionNote")
    resolved = note("bob", old, "SECRET nit", type="DiffNote", resolvable=True, resolved=True,
                    resolved_by={"username": "alice"}, resolved_at=new)
    resolved["updated_at"] = new  # resolving touches the note
    comment = note("bob", new, "SECRET looks good overall")
    bot = note("project_4_bot_x", new, "SECRET coverage 80%")
    notes = [comment, bot, resolved, alice_reply, thread_start]  # newest updated first; thread_start is too old
    discussions = [{"notes": [thread_start, alice_reply]}, {"notes": [resolved]}, {"notes": [comment]}, {"notes": [bot]}]
    calls = []
    real = gitlab.get_all, gitlab.get

    def get_all(path, **q):
        calls.append(path)
        return [mr] if path == "merge_requests" else discussions if path.endswith("/discussions") else []

    def get(path, **q):
        assert q["order_by"] == "updated_at"
        return notes, {}

    gitlab.get_all, gitlab.get = get_all, get
    try:
        events = server.mr_events(now - timedelta(minutes=10))
    finally:
        gitlab.get_all, gitlab.get = real
    got = sorted((e["kind"], e["to"], e["by"]) for e in events)
    # alice replied in bob's thread and resolved bob's other one; bob commented on alice's MR.
    # Bots are ignored, nobody hears about their own comment, and the old thread start isn't re-sent.
    assert got == [("commented", "alice", "@bob.mm"), ("replied", "bob.mm", "@alice"), ("resolved", "bob.mm", "@alice")], got
    assert calls.count("projects/demo%2Fother/merge_requests/4/discussions") == 1  # read once, only because needed
    assert all(e["brief"] is None and e["actor"] in ("bob", "alice") for e in events)
    for e in events:  # comment text never reaches a DM
        text = message(e)
        assert "SECRET" not in text and text.count("](") == 1, text


def test_throttle():
    """Needs Postgres: TEST_DATABASE_URL=postgresql://... (skipped without it, e.g. in CI)."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        return
    from datetime import timezone

    import psycopg

    from docent_mcp import notify

    def event(id_, kind="commented", actor="bob"):
        return {"id": f"{id_}:alice", "kind": kind, "to": "alice", "by": f"@{actor}", "actor": actor, "brief": None,
                "at": "", "ref": "demo/other!4", "title": "T", "url": "u"}

    def poll(*events):
        until = datetime.now(timezone.utc).isoformat()
        notify.call = lambda *a, **k: {"events": list(events), "until": until}
        notify.collect(db, "http://events", "t", {"alice"})
        return [r[0] for r in db.execute("SELECT id FROM docent_notifications WHERE message <> 'throttled' ORDER BY id")]

    real = notify.call
    with psycopg.connect(url, autocommit=False) as db:
        db.execute("DROP TABLE IF EXISTS docent_notifications, docent_notifier_cursor, docent_notifier_runs")
        db.execute(notify.SCHEMA)
        db.commit()
        try:
            # A review session: three comments and a reply by bob within minutes -> one DM.
            assert poll(event(1), event(2), event(3, "replied")) == ["1:alice"]
            assert poll(event(2), event(4)) == ["1:alice"]  # next poll overlaps: still quiet
            assert poll(event(5, actor="bob")) == ["1:alice", "5:alice"]  # someone else: own window
            assert poll(event(6, "resolved")) == ["1:alice", "5:alice", "6:alice"]  # resolves: own window
            # 16 minutes after the DM: the next comment is told again.
            db.execute("UPDATE docent_notifications SET created_at = now() - interval '16 minutes'")
            db.commit()
            assert poll(event(7)) == ["1:alice", "5:alice", "6:alice", "7:alice"]
        finally:
            notify.call = real
            db.execute("DROP TABLE docent_notifications, docent_notifier_cursor, docent_notifier_runs")
            db.commit()


def test_ball_with_author():
    from docent_mcp.server import ball_with_author

    t = lambda m: f"2026-10-18T10:{m:02d}:00Z"  # noqa: E731
    assert not ball_with_author([], "alice", "bob")  # bob hasn't looked yet: waiting for bob
    assert ball_with_author([note("bob", t(1))], "alice", "BOB")  # bob commented, alice silent
    assert ball_with_author([note("bob", t(1), "requested changes", system=True)], "alice", "bob")
    assert not ball_with_author([note("bob", t(1)), note("alice", t(2), "fixed")], "alice", "bob")  # alice answered
    assert not ball_with_author([note("bob", t(1)), note("alice", t(2), "added 2 commits", system=True)], "alice", "bob")
    resolved = note("bob", t(1), resolvable=True, resolved=True, resolved_by={"username": "alice"}, resolved_at=t(3))
    assert not ball_with_author([resolved], "alice", "bob")  # alice resolved bob's thread
    assert ball_with_author([note("alice", t(1)), note("bob", t(2))], "alice", "bob")  # bob commented after
    assert ball_with_author([note("bob", t(1)), note("project_7_bot_x", t(2))], "alice", "bob")  # bots don't answer
    assert not ball_with_author([note("bob", t(1), "assigned to @bob", system=True)], "alice", "bob")  # not a review
    assert not ball_with_author([note("alice", t(1))], "alice", "alice")


def test_waiting():
    from datetime import timedelta, timezone

    from docent_mcp import server

    created = datetime.now(timezone.utc).isoformat()
    later = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()

    def mr(project, iid, author="alice"):
        return {"iid": iid, "title": "t", "web_url": "u", "author": {"username": author}, "labels": [],
                "created_at": created, "references": {"full": f"{project}!{iid}"}}

    def get_all(path, **q):
        if path.endswith("/6/notes"):  # bob commented, alice hasn't answered: not waiting for bob
            return [note("bob", created, "nit: rename this")]
        if path.endswith("/7/notes"):  # bob commented, alice answered: waiting for bob again
            return [note("bob", created, "nit"), note("alice", later, "done")]
        if path != "merge_requests":
            return []
        if q.get("reviewer_username") == "bob":
            return [mr("demo/other", 1), mr("demo/other", 2), mr("x/secret", 3), mr("demo/other", 6), mr("demo/other", 7)]
        if q.get("assignee_username") == "bob":
            return [mr("demo/other", 4), mr("demo/other", 5, author="bob")]  # own MR: not "waiting for you"
        return []

    def get(path, **q):  # bob already reviewed !2
        return [{"user": {"username": "bob"}, "state": "reviewed" if "/2/" in path else "unreviewed"}], {}

    real = gitlab.get_all, gitlab.get
    gitlab.get_all, gitlab.get = get_all, get
    try:
        people = server.waiting()
    finally:
        gitlab.get_all, gitlab.get = real
    assert sorted(i["ref"] for i in people["bob.mm"]) == ["demo/other!1", "demo/other!4", "demo/other!7"]
    assert people["alice"] == []


def test_pending():
    from datetime import timezone

    from docent_mcp import server

    created = datetime.now(timezone.utc).isoformat()

    def mr(project, iid, draft=False):
        return {"iid": iid, "title": "t", "web_url": "u", "author": {"username": "alice"}, "labels": [],
                "created_at": created, "draft": draft, "references": {"full": f"{project}!{iid}"}}

    def get_all(path, **q):
        if path == "merge_requests":  # "my reviews": one instance-wide call
            assert q["reviewer_username"] == "bob"
            return [mr("demo/other", 1), mr("x/secret", 2), mr("demo/other", 8)]
        if path.endswith("/8/notes"):  # bob commented on !8 and alice hasn't answered: not in bob's list
            return [note("bob", created, "why?")]
        if path.endswith("/merge_requests"):  # digest: one call per project
            return [mr("demo/other", 1), mr("demo/other", 5, draft=True)]
        return []  # diffs, notes

    def get(path, **q):
        return [{"user": {"username": "bob"}, "state": "unreviewed"}], {}

    real = gitlab.get_all, gitlab.get
    gitlab.get_all, gitlab.get = get_all, get
    try:
        mine = server._pending(["demo/other"], people.GITLAB_USERNAME["bob.mm"])
        assert [f["ref"] for f in mine] == ["demo/other!1"]
        assert mine[0]["reviewers"] == [{"username": "bob", "person": "bob.mm", "mention": "@bob.mm",
                                         "state": "unreviewed"}]
        assert mine[0]["author"] == {"username": "alice", "person": "alice", "mention": "@alice"}
        assert [f["ref"] for f in server._pending(["demo/other", "demo/review-test"])] == ["demo/other!1", "demo/review-test!1"]  # drafts skipped
    finally:
        gitlab.get_all, gitlab.get = real


_READINESS_PATH = "projects/demo%2Freview-test/merge_requests/42"
_USE_DEFAULT = object()


def _ready_mr(**updates):
    mr = {
        "iid": 42, "title": "Add search", "state": "opened", "draft": False,
        "web_url": "https://gitlab.example/demo/review-test/-/merge_requests/42",
        "source_branch": "feat/search", "target_branch": "main",
        "has_conflicts": False, "merge_status": "can_be_merged", "detailed_merge_status": "mergeable",
        "head_pipeline": {"id": 7, "status": "success", "web_url": "https://gitlab.example/pipelines/7"},
    }
    mr.update(updates)
    return mr


_READY_APPROVALS = {"approvals_required": 1, "approvals_left": 0,
                    "approved_by": [{"user": {"username": "bob"}}]}
_READY_DISCUSSIONS = [{"notes": [
    {"body": "nit", "resolvable": True, "resolved": True},
    {"body": "thanks", "resolvable": False, "resolved": False},
]}]
_READY_DIFFS = [{"old_path": "src/app.py", "new_path": "src/app.py",
                 "new_file": False, "deleted_file": False, "renamed_file": False, "diff": "+x"}]


def _readiness(mr=None, approvals=_USE_DEFAULT, discussions=_USE_DEFAULT, diffs=_USE_DEFAULT):
    from docent_mcp import server

    mr = _ready_mr() if mr is None else mr
    approvals = _READY_APPROVALS if approvals is _USE_DEFAULT else approvals
    discussions = _READY_DISCUSSIONS if discussions is _USE_DEFAULT else discussions
    diffs = _READY_DIFFS if diffs is _USE_DEFAULT else diffs

    def get(path, **q):
        if path == _READINESS_PATH:
            if isinstance(mr, Exception):
                raise mr
            return mr, {}
        if path == f"{_READINESS_PATH}/approvals":
            if isinstance(approvals, Exception):
                raise approvals
            return approvals, {}
        if path == f"{_READINESS_PATH}/discussions":
            if isinstance(discussions, Exception):
                raise discussions
            return discussions, {}
        if path == f"{_READINESS_PATH}/diffs":
            if isinstance(diffs, Exception):
                raise diffs
            return diffs, {}
        raise AssertionError(f"unexpected GET {path}")

    def unused_get_all(*args, **kwargs):
        raise AssertionError("readiness must paginate with GET so truncation is detectable")

    real = gitlab.get, gitlab.get_all
    gitlab.get, gitlab.get_all = get, unused_get_all
    try:
        return server.mr_readiness(project="demo/review-test", iid=42, caller="alice",
                                   caller_proof=server.sign("alice"))
    finally:
        gitlab.get, gitlab.get_all = real


def _codes(items):
    return [item["code"] for item in items]


def _tool_raises(**kwargs):
    from mcp.server.mcpserver.exceptions import ToolError

    from docent_mcp import server
    try:
        server.mr_readiness(**kwargs)
    except ToolError as exc:
        return str(exc)
    return None


def test_readiness_ready_and_review_vs_merge():
    report = _readiness()
    assert report["merge_request"] == {
        "ref": "demo/review-test!42", "project": "demo/review-test", "iid": 42, "title": "Add search",
        "state": "opened", "draft": False, "url": "https://gitlab.example/demo/review-test/-/merge_requests/42",
        "source_branch": "feat/search", "target_branch": "main",
    }
    assert report["review_readiness"] == {"status": "ready", "reasons": []}
    assert report["merge_readiness"] == {"status": "ready", "reasons": []}
    assert report["blockers"] == [] and report["warnings"] == []
    assert report["pipeline"]["status"] == "passed" and report["pipeline"]["raw_status"] == "success"
    assert report["mergeability"]["conflicts"] is False and report["mergeability"]["state"] == "available"
    assert report["approvals"] == {"state": "available", "required": 1, "received": 1, "remaining": 0,
                                   "satisfied": True, "reason": None}
    assert report["discussions"]["state"] == "available"
    assert report["discussions"]["unresolved"] == 0 and report["discussions"]["all_resolved"] is True
    assert report["changes"]["total_files"] == 1 and report["changes"]["modified"] == 1
    assert report["data_completeness"]["state"] == "complete"
    assert report["data_completeness"]["complete"] is True
    assert "computed_at" in report

    # Ready for review while blocked from merging: failed pipeline only blocks merge readiness.
    report = _readiness(mr=_ready_mr(head_pipeline={"id": 8, "status": "failed"}))
    assert report["review_readiness"]["status"] == "ready"
    assert report["merge_readiness"]["status"] == "not_ready"
    assert _codes(report["blockers"]) == ["pipeline_failed"]

    # Draft blocks both; review and merge readiness stay separate fields.
    report = _readiness(mr=_ready_mr(draft=True))
    assert report["review_readiness"]["status"] == "not_ready"
    assert report["merge_readiness"]["status"] == "not_ready"
    assert _codes(report["review_readiness"]["reasons"]) == ["draft_mr"]
    assert _codes(report["blockers"]) == ["draft_mr"]

    # Closed MRs are ready for neither.
    report = _readiness(mr=_ready_mr(state="closed"))
    assert report["review_readiness"]["status"] == "not_ready"
    assert report["merge_readiness"]["status"] == "not_ready"
    assert _codes(report["blockers"]) == ["mr_not_open"]

    # Unknown draft metadata never becomes ready; legacy work_in_progress is accepted as draft evidence.
    mr = _ready_mr()
    del mr["draft"]
    report = _readiness(mr=mr)
    assert report["review_readiness"]["status"] == "unknown"
    assert report["merge_readiness"]["status"] == "unknown"
    assert _codes(report["warnings"]) == ["draft_status_unknown"]
    assert report["data_completeness"]["incomplete_sources"] == ["merge_request"]
    legacy = _ready_mr(work_in_progress=True)
    del legacy["draft"]
    report = _readiness(mr=legacy)
    assert _codes(report["blockers"]) == ["draft_mr"]


def test_readiness_pipeline_states():
    cases = {
        "failed": ("not_ready", "pipeline_failed", False),
        "canceled": ("not_ready", "pipeline_canceled", False),
        "running": ("not_ready", "pipeline_running", False),
        "pending": ("not_ready", "pipeline_pending", False),
        "created": ("not_ready", "pipeline_pending", False),
        "waiting_for_resource": ("not_ready", "pipeline_pending", False),
        "skipped": ("unknown", "pipeline_not_passed", False),
        "manual": ("unknown", "pipeline_not_passed", False),
        "unrecognized": ("unknown", "pipeline_unknown", True),
    }
    for raw, (status, code, incomplete) in cases.items():
        report = _readiness(mr=_ready_mr(head_pipeline={"id": 9, "status": raw}))
        assert report["review_readiness"]["status"] == "ready", raw
        assert report["merge_readiness"]["status"] == status, raw
        if status == "not_ready":
            assert _codes(report["blockers"]) == [code], raw
        else:
            assert report["blockers"] == [] and _codes(report["warnings"]) == [code], raw
        assert ("pipeline" in report["data_completeness"]["incomplete_sources"]) is incomplete, raw

    report = _readiness(mr=_ready_mr(head_pipeline=None))
    assert report["pipeline"]["status"] == "no_pipeline"
    assert report["review_readiness"]["status"] == "ready"
    assert report["merge_readiness"]["status"] == "unknown"
    assert report["blockers"] == [] and _codes(report["warnings"]) == ["pipeline_missing"]
    assert report["data_completeness"]["complete"] is True  # absence of a pipeline is known, but not a passed check

    report = _readiness(mr=_ready_mr(head_pipeline="broken"))
    assert report["pipeline"]["status"] == "unknown" and report["pipeline"]["reason"] == "invalid_response"
    assert report["merge_readiness"]["status"] == "unknown"


def test_readiness_conflicts_and_mergeability():
    report = _readiness(mr=_ready_mr(has_conflicts=True, detailed_merge_status="conflict"))
    assert report["review_readiness"]["status"] == "ready"
    assert report["merge_readiness"]["status"] == "not_ready"
    assert _codes(report["blockers"]) == ["merge_conflicts"]
    assert report["blockers"][0]["evidence"]["conflicts"] is True

    mr = _ready_mr(merge_status="cannot_be_merged")
    del mr["has_conflicts"]
    del mr["detailed_merge_status"]
    report = _readiness(mr=mr)
    assert report["mergeability"]["conflicts"] is True
    assert _codes(report["blockers"]) == ["merge_conflicts"]

    # Older GitLab without detailed_merge_status can still establish that there are no conflicts.
    mr = _ready_mr(merge_status="can_be_merged")
    del mr["has_conflicts"]
    del mr["detailed_merge_status"]
    report = _readiness(mr=mr)
    assert report["mergeability"]["conflicts"] is False
    assert report["merge_readiness"]["status"] == "ready"

    report = _readiness(mr=_ready_mr(detailed_merge_status="checking"))
    assert report["mergeability"]["pending_check"] is True
    assert report["merge_readiness"]["status"] == "unknown"
    assert _codes(report["warnings"]) == ["mergeability_checking"]
    assert "mergeability" in report["data_completeness"]["incomplete_sources"]

    mr = _ready_mr()
    for key in ("has_conflicts", "merge_status", "detailed_merge_status"):
        del mr[key]
    report = _readiness(mr=mr)
    assert report["mergeability"]["state"] == "unknown"
    assert report["merge_readiness"]["status"] == "unknown"
    assert _codes(report["warnings"]) == ["mergeability_unknown"]

    report = _readiness(mr=_ready_mr(detailed_merge_status="need_rebase"))
    assert report["mergeability"]["rebase_required"] is True
    assert report["merge_readiness"]["status"] == "not_ready"
    assert _codes(report["blockers"]) == ["mergeability_blocked"]
    assert report["blockers"][0]["evidence"] == {"detailed_merge_status": "need_rebase"}


def test_readiness_approvals():
    report = _readiness(approvals={"approvals_required": 2, "approved_by": [{"user": {"username": "bob"}}]})
    assert report["review_readiness"]["status"] == "ready"
    assert report["merge_readiness"]["status"] == "not_ready"
    assert _codes(report["blockers"]) == ["approvals_insufficient"]
    assert report["approvals"] == {"state": "available", "required": 2, "received": 1, "remaining": 1,
                                   "satisfied": False, "reason": None}
    assert report["blockers"][0]["evidence"] == {"received": 1, "required": 2}

    report = _readiness(approvals={"approvals_required": 2, "approved_by": [
        {"user": {"username": "bob"}}, {"user": {"username": "carol"}}, {"user": {"username": "bob"}},
    ]})
    assert report["approvals"]["received"] == 2 and report["approvals"]["satisfied"] is True
    assert report["merge_readiness"]["status"] == "ready"

    report = _readiness(approvals={"approvals_required": 0, "approved_by": []})
    assert report["approvals"]["satisfied"] is True and report["approvals"]["remaining"] == 0
    assert report["merge_readiness"]["status"] == "ready"

    not_found = urllib.error.HTTPError("https://gitlab.example", 404, "Not Found", None, None)
    report = _readiness(approvals=not_found)
    assert report["approvals"] == {"state": "not_configured", "required": None, "received": None,
                                   "remaining": None, "satisfied": None, "reason": "http_404"}
    assert report["merge_readiness"]["status"] == "unknown"
    assert report["blockers"] == [] and _codes(report["warnings"]) == ["approvals_not_configured"]
    assert report["data_completeness"]["incomplete_sources"] == ["approvals"]

    server_error = urllib.error.HTTPError("https://gitlab.example", 500, "Error", None, None)
    report = _readiness(approvals=server_error)
    assert report["approvals"]["state"] == "unavailable" and report["approvals"]["reason"] == "http_500"
    assert report["merge_readiness"]["status"] == "unknown"
    assert _codes(report["warnings"]) == ["approvals_unavailable"]

    for malformed in ({"approved_by": []}, {"approvals_required": 1}, [], None,
                      {"approvals_required": 1, "approved_by": [{"user": {}}]}):
        report = _readiness(approvals=malformed)
        assert report["approvals"]["state"] == "partial", malformed
        assert report["approvals"]["satisfied"] is None, malformed
        assert report["merge_readiness"]["status"] == "unknown", malformed
        assert _codes(report["warnings"]) == ["approvals_partial"], malformed
        assert "approvals" in report["data_completeness"]["incomplete_sources"], malformed


def test_readiness_discussions():
    discussions = [
        {"notes": [{"resolvable": True, "resolved": False}, {"resolvable": True, "resolved": False}]},
        {"notes": [{"resolvable": True, "resolved": True}]},
        {"notes": [{"resolvable": False, "resolved": False, "body": "looks good"}]},
        {"notes": [{"system": True, "body": "assigned to @alice"}]},
    ]
    report = _readiness(discussions=discussions)
    assert report["discussions"] == {"state": "available", "total": 4, "unresolved": 1,
                                     "all_resolved": False, "reason": None}
    assert report["review_readiness"]["status"] == "ready"
    assert report["merge_readiness"]["status"] == "not_ready"
    assert _codes(report["blockers"]) == ["unresolved_discussions"]
    assert report["blockers"][0]["evidence"] == {"unresolved": 1, "total": 4}

    # Ordinary comments and resolved threads are not unresolved discussions.
    report = _readiness(discussions=[{"notes": [{"resolvable": False, "resolved": False},
                                                 {"resolvable": True, "resolved": True}]}])
    assert report["discussions"]["unresolved"] == 0 and report["discussions"]["all_resolved"] is True
    assert report["merge_readiness"]["status"] == "ready"

    report = _readiness(discussions=[])
    assert report["discussions"] == {"state": "available", "total": 0, "unresolved": 0,
                                     "all_resolved": True, "reason": None}
    assert report["merge_readiness"]["status"] == "ready"

    for malformed in ([None], [{"notes": "bad"}], [{"notes": [None]}]):
        report = _readiness(discussions=malformed)
        assert report["discussions"]["state"] == "partial", malformed
        assert report["discussions"]["all_resolved"] is None, malformed
        assert report["merge_readiness"]["status"] == "unknown", malformed
        assert _codes(report["warnings"]) == ["discussions_partial"], malformed
        assert "discussions" in report["data_completeness"]["incomplete_sources"], malformed

    report = _readiness(discussions={})
    assert report["discussions"]["state"] == "unavailable"
    assert report["discussions"]["reason"] == "invalid_response"
    assert report["merge_readiness"]["status"] == "unknown"
    assert _codes(report["warnings"]) == ["discussions_unavailable"]


def test_readiness_changes_and_partial_api_failures():
    diffs = [
        {"old_path": "db/migrations/001_init.sql", "new_path": "db/migrations/001_init.sql", "new_file": True},
        {"old_path": "src/auth/login.py", "new_path": "src/auth/login.py", "new_file": False},
        {"old_path": "tests/test_old.py", "new_path": "tests/test_old.py", "deleted_file": True},
        {"old_path": "src/payment.py", "new_path": "src/billing/payment.py", "renamed_file": True},
    ]
    report = _readiness(diffs=diffs)
    changes = report["changes"]
    assert changes["state"] == "available"
    assert (changes["total_files"], changes["added"], changes["modified"], changes["deleted"]) == (4, 1, 2, 1)
    assert changes["sensitive_paths"] == policy.sensitive_paths(
        ["db/migrations/001_init.sql", "src/auth/login.py", "tests/test_old.py",
         "src/payment.py", "src/billing/payment.py"])
    assert changes["migration_paths"] == ["db/migrations/001_init.sql"]
    assert changes["test_paths"] == ["tests/test_old.py"]
    assert report["merge_readiness"]["status"] == "ready"  # change signals are informational, not gates

    report = _readiness(diffs=[])
    assert report["changes"]["state"] == "empty" and report["changes"]["total_files"] == 0
    assert report["changes"]["test_paths"] == [] and report["warnings"] == []
    assert report["data_completeness"]["state"] == "complete"
    assert report["merge_readiness"]["status"] == "ready"

    # A malformed diff entry makes the change summary partial instead of silently claiming completeness.
    report = _readiness(diffs=[None, {"old_path": None, "new_path": None}, {"new_path": "src/ok.py"}])
    assert report["changes"]["state"] == "partial"
    assert report["changes"]["total_files"] == 1 and report["changes"]["reason"] == "malformed_entries"
    assert report["merge_readiness"]["status"] == "unknown"
    assert _codes(report["warnings"]) == ["changes_partial"]
    assert "changes" in report["data_completeness"]["incomplete_sources"]

    report = _readiness(
        discussions=urllib.error.URLError("discussions down"),
        diffs=urllib.error.HTTPError("https://gitlab.example", 500, "Error", None, None),
    )
    assert report["discussions"]["state"] == "unavailable" and report["discussions"]["reason"] == "connection_error"
    assert report["changes"]["state"] == "unavailable" and report["changes"]["reason"] == "http_500"
    assert report["blockers"] == []
    assert _codes(report["warnings"]) == ["discussions_unavailable", "changes_unavailable"]
    assert report["merge_readiness"]["status"] == "unknown"
    assert report["data_completeness"]["incomplete_sources"] == ["discussions", "changes"]

    report = _readiness(diffs={})
    assert report["changes"]["state"] == "unavailable"
    assert report["changes"]["reason"] == "invalid_response"
    assert report["merge_readiness"]["status"] == "unknown"


def test_readiness_auth_identifiers_and_bad_responses():
    from docent_mcp import server

    calls = []

    def fail_get(*args, **kwargs):
        calls.append("get")
        raise AssertionError("GitLab must not be called")

    def fail_get_all(*args, **kwargs):
        calls.append("get_all")
        raise AssertionError("GitLab must not be called")

    real = gitlab.get, gitlab.get_all
    gitlab.get, gitlab.get_all = fail_get, fail_get_all
    try:
        proof = server.sign("alice")
        error = _tool_raises(project="secret/repo", iid=42, caller="alice", caller_proof=proof)
        assert error and "not available to you" in error
        error = _tool_raises(project="demo/review-test", iid=42, caller="alice", caller_proof="wrong")
        assert error == "unverified caller"
        error = _tool_raises(project="demo/review-test", iid=42, caller="alice", caller_proof="")
        assert error == "unverified caller"
        for project in ("", "   ", 123, None):
            error = _tool_raises(project=project, iid=42, caller="alice", caller_proof=proof)
            assert error and "project must be" in error, project
        for iid in (0, -1, True, "42", None):
            error = _tool_raises(project="demo/review-test", iid=iid, caller="alice", caller_proof=proof)
            assert error and "iid must be" in error, iid
        assert calls == []
    finally:
        gitlab.get, gitlab.get_all = real

    # Malformed or missing MR responses fail closed rather than producing a readiness report.
    for payload, expected in (({}, "missing state"), ({"state": ""}, "missing state"),
                              (None, "invalid merge request response"), ([], "invalid merge request response")):
        def get(path, **q):
            return payload, {}
        real = gitlab.get, gitlab.get_all
        gitlab.get, gitlab.get_all = get, lambda *a, **k: []
        try:
            from docent_mcp import readiness
            try:
                readiness.analyze("demo/review-test", 42, ["demo/review-test"])
                raise AssertionError("invalid MR response accepted")
            except ValueError as exc:
                assert expected in str(exc)
        finally:
            gitlab.get, gitlab.get_all = real


def test_readiness_read_only_endpoints():
    from docent_mcp import server

    requested = []

    def get(path, **q):
        if q:
            assert q == {"per_page": 100, "page": 1}
        requested.append(path)
        if path == _READINESS_PATH:
            return _ready_mr(), {}
        if path == f"{_READINESS_PATH}/approvals":
            return _READY_APPROVALS, {}
        if path == f"{_READINESS_PATH}/discussions":
            return _READY_DISCUSSIONS, {}
        assert path == f"{_READINESS_PATH}/diffs"
        return _READY_DIFFS, {}

    def unused_get_all(*args, **kwargs):
        raise AssertionError("readiness must not use the silently truncating helper")

    real = gitlab.get, gitlab.get_all
    gitlab.get, gitlab.get_all = get, unused_get_all
    try:
        server.mr_readiness(project="demo/review-test", iid=42, caller="alice",
                            caller_proof=server.sign("alice"))
    finally:
        gitlab.get, gitlab.get_all = real
    assert sorted(requested) == sorted([
        _READINESS_PATH, f"{_READINESS_PATH}/approvals",
        f"{_READINESS_PATH}/discussions", f"{_READINESS_PATH}/diffs",
    ])


def test_readiness_pagination_completeness():
    from docent_mcp import server

    # Multiple pages are joined; an empty final page is fine.
    pages = {
        1: ([{"notes": [{"resolvable": True, "resolved": False}]}], {"X-Next-Page": "2"}),
        2: ([{"notes": [{"resolvable": True, "resolved": True}]}], {"X-Next-Page": ""}),
    }
    calls = []
    def get_multi(path, **q):
        if path == _READINESS_PATH:
            return _ready_mr(), {}
        if path == f"{_READINESS_PATH}/approvals":
            return _READY_APPROVALS, {}
        if path == f"{_READINESS_PATH}/diffs":
            return _READY_DIFFS, {}
        if path == f"{_READINESS_PATH}/discussions":
            calls.append(q["page"])
            return pages[q["page"]]
        raise AssertionError(path)

    real = gitlab.get, gitlab.get_all
    gitlab.get, gitlab.get_all = get_multi, lambda *a, **k: (_ for _ in ()).throw(AssertionError())
    try:
        report = server.mr_readiness(project="demo/review-test", iid=42, caller="alice",
                                     caller_proof=server.sign("alice"))
    finally:
        gitlab.get, gitlab.get_all = real
    assert calls == [1, 2]
    assert report["discussions"]["state"] == "available"
    assert report["discussions"]["total"] == 2 and report["discussions"]["unresolved"] == 1
    assert report["merge_readiness"]["status"] == "not_ready"
    assert _codes(report["blockers"]) == ["unresolved_discussions"]

    # Hitting the page cap with another page pending must never look complete.
    def get_truncated(path, **q):
        if path == _READINESS_PATH:
            return _ready_mr(), {}
        if path == f"{_READINESS_PATH}/approvals":
            return _READY_APPROVALS, {}
        if path == f"{_READINESS_PATH}/discussions":
            return [], {"X-Next-Page": str(q["page"] + 1)}
        if path == f"{_READINESS_PATH}/diffs":
            return _READY_DIFFS, {}
        raise AssertionError(path)

    gitlab.get, gitlab.get_all = get_truncated, lambda *a, **k: (_ for _ in ()).throw(AssertionError())
    try:
        report = server.mr_readiness(project="demo/review-test", iid=42, caller="alice",
                                     caller_proof=server.sign("alice"))
    finally:
        gitlab.get, gitlab.get_all = real
    assert report["discussions"] == {
        "state": "partial", "total": None, "unresolved": None, "all_resolved": None,
        "reason": "truncated_pagination",
    }
    assert report["merge_readiness"]["status"] == "unknown"
    assert _codes(report["warnings"]) == ["discussions_partial"]
    assert report["data_completeness"]["incomplete_sources"] == ["discussions"]

    # At the page cap exactly with no next page, the result is complete.
    pages_ok = 0
    def get_exact_cap(path, **q):
        nonlocal pages_ok
        if path == _READINESS_PATH:
            return _ready_mr(), {}
        if path == f"{_READINESS_PATH}/approvals":
            return _READY_APPROVALS, {}
        if path == f"{_READINESS_PATH}/discussions":
            pages_ok += 1
            if q["page"] < gitlab.MAX_PAGES:
                return [{"notes": []}], {"X-Next-Page": str(q["page"] + 1)}
            return [{"notes": []}], {"X-Next-Page": "0"}
        if path == f"{_READINESS_PATH}/diffs":
            return _READY_DIFFS, {}
        raise AssertionError(path)

    gitlab.get, gitlab.get_all = get_exact_cap, lambda *a, **k: (_ for _ in ()).throw(AssertionError())
    try:
        report = server.mr_readiness(project="demo/review-test", iid=42, caller="alice",
                                     caller_proof=server.sign("alice"))
    finally:
        gitlab.get, gitlab.get_all = real
    assert pages_ok == gitlab.MAX_PAGES
    assert report["discussions"]["state"] == "available"
    assert report["discussions"]["total"] == gitlab.MAX_PAGES

    # A failed later page makes the source unavailable instead of keeping the partial prefix as final.
    def get_failed_page(path, **q):
        if path == _READINESS_PATH:
            return _ready_mr(), {}
        if path == f"{_READINESS_PATH}/approvals":
            return _READY_APPROVALS, {}
        if path == f"{_READINESS_PATH}/discussions":
            if q["page"] == 1:
                return [{"notes": []}], {"X-Next-Page": "2"}
            raise urllib.error.HTTPError("https://gitlab.example", 500, "Error", None, None)
        if path == f"{_READINESS_PATH}/diffs":
            return _READY_DIFFS, {}
        raise AssertionError(path)

    gitlab.get, gitlab.get_all = get_failed_page, lambda *a, **k: (_ for _ in ()).throw(AssertionError())
    try:
        report = server.mr_readiness(project="demo/review-test", iid=42, caller="alice",
                                     caller_proof=server.sign("alice"))
    finally:
        gitlab.get, gitlab.get_all = real
    assert report["discussions"]["state"] == "unavailable"
    assert report["discussions"]["reason"] == "http_500"
    assert report["merge_readiness"]["status"] == "unknown"
    assert _codes(report["warnings"]) == ["discussions_unavailable"]

    # Diffs pagination is covered by the same completeness rule.
    def get_truncated_diffs(path, **q):
        if path == _READINESS_PATH:
            return _ready_mr(), {}
        if path == f"{_READINESS_PATH}/approvals":
            return _READY_APPROVALS, {}
        if path == f"{_READINESS_PATH}/discussions":
            return _READY_DISCUSSIONS, {}
        if path == f"{_READINESS_PATH}/diffs":
            return _READY_DIFFS, {"X-Next-Page": str(q["page"] + 1)}
        raise AssertionError(path)

    gitlab.get, gitlab.get_all = get_truncated_diffs, lambda *a, **k: (_ for _ in ()).throw(AssertionError())
    try:
        report = server.mr_readiness(project="demo/review-test", iid=42, caller="alice",
                                     caller_proof=server.sign("alice"))
    finally:
        gitlab.get, gitlab.get_all = real
    assert report["changes"]["state"] == "partial"
    assert report["changes"]["reason"] == "truncated_pagination"
    assert report["changes"]["total_files"] is None
    assert report["merge_readiness"]["status"] == "unknown"
    assert report["data_completeness"]["incomplete_sources"] == ["changes"]

    # Invalid pagination headers and non-list pages are not trusted as complete.
    for header in ("not-a-number", "-1", "1"):
        def get_bad_header(path, header=header, **q):
            if path == _READINESS_PATH:
                return _ready_mr(), {}
            if path == f"{_READINESS_PATH}/approvals":
                return _READY_APPROVALS, {}
            if path == f"{_READINESS_PATH}/discussions":
                return [{"notes": []}], {"X-Next-Page": header}
            if path == f"{_READINESS_PATH}/diffs":
                return _READY_DIFFS, {}
            raise AssertionError(path)

        gitlab.get, gitlab.get_all = get_bad_header, lambda *a, **k: (_ for _ in ()).throw(AssertionError())
        try:
            report = server.mr_readiness(project="demo/review-test", iid=42, caller="alice",
                                         caller_proof=server.sign("alice"))
        finally:
            gitlab.get, gitlab.get_all = real
        assert report["discussions"]["reason"] == "invalid_pagination", header
        assert report["discussions"]["state"] == "unavailable", header
        assert report["merge_readiness"]["status"] == "unknown", header

    def get_bad_page(path, **q):
        if path == _READINESS_PATH:
            return _ready_mr(), {}
        if path == f"{_READINESS_PATH}/approvals":
            return _READY_APPROVALS, {}
        if path == f"{_READINESS_PATH}/discussions":
            return {"not": "a list"}, {}
        if path == f"{_READINESS_PATH}/diffs":
            return _READY_DIFFS, {}
        raise AssertionError(path)

    gitlab.get, gitlab.get_all = get_bad_page, lambda *a, **k: (_ for _ in ()).throw(AssertionError())
    try:
        report = server.mr_readiness(project="demo/review-test", iid=42, caller="alice",
                                     caller_proof=server.sign("alice"))
    finally:
        gitlab.get, gitlab.get_all = real
    assert report["discussions"]["state"] == "unavailable"
    assert report["discussions"]["reason"] == "invalid_response"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
