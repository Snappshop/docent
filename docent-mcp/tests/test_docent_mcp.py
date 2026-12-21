"""Self-check for the rules, the GitLab fence and the auth guard. Run: python -m tests.test_docent_mcp"""

import asyncio
import os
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


def test_reviewer_load():
    from docent_mcp import server

    # Fixed "now" so waiting time and SLA breaches are deterministic.
    now = datetime(2026, 10, 17, 10, tzinfo=T)  # Saturday 10:00 Tehran (a workday)
    real_now = server._now
    server._now = lambda: now
    created = "2026-10-10T10:00:00+03:30"  # Saturday 10:00 Tehran, a week before `now`
    first_review = "2026-10-10T12:00:00+03:30"  # 2 working hours after opening

    def mr(project, iid, author, draft=False, state="opened"):
        return {
            "iid": iid,
            "title": f"t{iid}",
            "web_url": f"https://git/{project}/{iid}",
            "author": {"username": author},
            "labels": [],
            "created_at": created,
            "draft": draft,
            "state": state,
            "references": {"full": f"{project}!{iid}"},
        }

    # !1 : demo/other, author mallory, bob+alice both unreviewed (first review at 12:00 -> 2h wait)
    # !2 : demo/other, draft, bob unreviewed              -> excluded (draft)
    # !3 : demo/other, closed, bob unreviewed             -> excluded (not opened)
    # !4 : demo/other, author bob, alice unreviewed       -> alice pending (reviewer is not author)
    # !5 : demo/other, author alice, bob reviewed         -> bob NOT pending (already reviewed)
    # !6 : review-test, author alice, bob unreviewed      -> bob pending (caller alice sees review-test)
    # !7 : demo/other, author alice, bob unreviewed       -> bob pending (no first review: 40h wait, past SLA)
    mrs = {
        1: mr("demo/other", 1, "mallory"),
        2: mr("demo/other", 2, "mallory", draft=True),
        3: mr("demo/other", 3, "mallory", state="closed"),
        4: mr("demo/other", 4, "bob"),
        5: mr("demo/other", 5, "alice"),
        6: mr("demo/review-test", 6, "alice"),
        7: mr("demo/other", 7, "alice"),
    }
    reviewers_by_iid = {
        1: [
            {"user": {"username": "bob"}, "state": "unreviewed"},
            {"user": {"username": "alice"}, "state": "unreviewed"},
        ],
        2: [{"user": {"username": "bob"}, "state": "unreviewed"}],
        3: [{"user": {"username": "bob"}, "state": "unreviewed"}],
        4: [{"user": {"username": "alice"}, "state": "unreviewed"}],
        5: [{"user": {"username": "bob"}, "state": "reviewed"}],
        6: [{"user": {"username": "bob"}, "state": "unreviewed"}],
        7: [{"user": {"username": "bob"}, "state": "unreviewed"}],
    }
    # One added line per MR -> 2 min estimate (min 2 min).
    diffs_by_iid = {
        i: [{"new_path": f"src/{i}.py", "old_path": f"src/{i}.py", "diff": "+a\n"}]
        for i in mrs
    }
    # !1 and !4 got a first review (by a third party "carol") at 12:00; !6 and !7 have none.
    notes_by_iid = {
        1: [note("carol", first_review, "requested changes", system=True)],
        4: [note("carol", first_review, "requested changes", system=True)],
    }

    real = gitlab.get_all, gitlab.get

    def get_all(path, **q):
        if path == "merge_requests":
            ru = q.get("reviewer_username")
            return [
                m
                for m in mrs.values()
                if m["state"] == "opened"
                and not m.get("draft")
                and (ru is None or ru in {r["user"]["username"] for r in reviewers_by_iid[m["iid"]]})
            ]
        if path.endswith("/diffs"):
            iid = int(path.split("/")[3])
            return diffs_by_iid.get(iid, [])
        if path.endswith("/notes"):
            iid = int(path.split("/")[3])
            return notes_by_iid.get(iid, [])
        return []

    def get(path, **q):
        iid = int(path.split("/")[3])
        return reviewers_by_iid.get(iid, []), {}

    gitlab.get_all, gitlab.get = get_all, get
    try:
        result = server.reviewer_load(caller="alice", caller_proof=server.sign("alice"))
    finally:
        gitlab.get_all, gitlab.get = real
        server._now = real_now

    assert result["reviewers"][0]["username"] == "bob"  # most loaded first
    by_username = {r["username"]: r for r in result["reviewers"]}

    # bob: !1, !6, !7 pending -> 3 reviews, 6 min, 2 past SLA (!6, !7: no first review, old), oldest 40h
    assert by_username["bob"] == {
        "username": "bob",
        "person": "bob.mm",
        "mention": "@bob.mm",
        "pending_reviews": 3,
        "total_estimated_minutes": 6,
        "past_sla": 2,
        "oldest_waiting_hours": 40.0,
    }, by_username["bob"]
    # alice: !1, !4 pending -> 2 reviews, 4 min, 0 past SLA (both first-reviewed at 12:00), oldest 2h
    assert by_username["alice"] == {
        "username": "alice",
        "person": "alice",
        "mention": "@alice",
        "pending_reviews": 2,
        "total_estimated_minutes": 4,
        "past_sla": 0,
        "oldest_waiting_hours": 2.0,
    }, by_username["alice"]
    # computed_at is the fixed ISO timestamp
    assert result["computed_at"] == now.isoformat()


def test_reviewer_load_scopes_to_caller_projects():
    """A caller only sees workload inside their own projects; review-test is not in bob's access."""
    from docent_mcp import server

    now = datetime(2026, 10, 17, 10, tzinfo=T)
    real_now = server._now
    server._now = lambda: now
    created = "2026-10-10T10:00:00+03:30"

    def mr(project, iid, author):
        return {
            "iid": iid,
            "title": "t",
            "web_url": f"https://git/{project}/{iid}",
            "author": {"username": author},
            "labels": [],
            "created_at": created,
            "references": {"full": f"{project}!{iid}"},
        }

    mrs = {
        1: mr("demo/other", 1, "mallory"),
        2: mr("demo/review-test", 2, "alice"),
    }
    reviewers_by_iid = {
        1: [{"user": {"username": "bob"}, "state": "unreviewed"}],
        2: [{"user": {"username": "bob"}, "state": "unreviewed"}],
    }
    diffs_by_iid = {
        i: [{"new_path": f"src/{i}.py", "old_path": f"src/{i}.py", "diff": "+a\n"}] for i in mrs
    }

    real = gitlab.get_all, gitlab.get

    def get_all(path, **q):
        if path == "merge_requests":
            ru = q.get("reviewer_username")
            return [
                m
                for m in mrs.values()
                if ru in {r["user"]["username"] for r in reviewers_by_iid[m["iid"]]}
            ]
        if path.endswith("/diffs"):
            iid = int(path.split("/")[3])
            return diffs_by_iid.get(iid, [])
        return []

    def get(path, **q):
        iid = int(path.split("/")[3])
        return reviewers_by_iid.get(iid, []), {}

    gitlab.get_all, gitlab.get = get_all, get
    try:
        # bob only has access to demo/other: review-test!2 must not add to his load.
        result = server.reviewer_load(caller="bob.mm", caller_proof=server.sign("bob.mm"))
    finally:
        gitlab.get_all, gitlab.get = real
        server._now = real_now

    by_username = {r["username"]: r for r in result["reviewers"]}
    # bob: only demo/other!1 (review-test!2 is outside his project scope), 40h wait, past SLA
    assert by_username["bob"] == {
        "username": "bob",
        "person": "bob.mm",
        "mention": "@bob.mm",
        "pending_reviews": 1,
        "total_estimated_minutes": 2,
        "past_sla": 1,
        "oldest_waiting_hours": 40.0,
    }, by_username["bob"]
    # alice's review-test MRs are not visible to caller bob either
    assert by_username["alice"]["pending_reviews"] == 0


def test_reviewer_load_zero_pending():
    """Reviewers with no pending reviews still appear, with zeros."""
    from datetime import timezone

    from docent_mcp import server

    real_now = server._now
    server._now = lambda: datetime(2026, 10, 17, 10, tzinfo=T)
    real = gitlab.get_all, gitlab.get
    gitlab.get_all, gitlab.get = lambda path, **q: [], lambda path, **q: ([], {})
    try:
        result = server.reviewer_load(caller="alice", caller_proof=server.sign("alice"))
    finally:
        gitlab.get_all, gitlab.get = real
        server._now = real_now

    by_username = {r["username"]: r for r in result["reviewers"]}
    assert set(by_username) == {"alice", "bob"}
    for r in by_username.values():
        assert r["pending_reviews"] == 0
        assert r["total_estimated_minutes"] == 0
        assert r["past_sla"] == 0
        assert r["oldest_waiting_hours"] == 0


def test_reviewer_load_unauthorized():
    from mcp.server.mcpserver.exceptions import ToolError

    from docent_mcp import server

    try:
        server.reviewer_load(caller="mallory", caller_proof=server.sign("mallory"))
        raise AssertionError("expected ToolError")
    except ToolError:
        pass


def test_reviewer_load_api_error_partial():
    """One reviewer's GitLab failure must not fail the whole list."""
    from datetime import timezone

    from docent_mcp import server
    import urllib.error

    now = datetime(2026, 10, 17, 10, tzinfo=T)
    real_now = server._now
    server._now = lambda: now
    created = "2026-10-10T10:00:00+03:30"

    def mr(project, iid, author):
        return {
            "iid": iid,
            "title": "t",
            "web_url": f"https://git/{project}/{iid}",
            "author": {"username": author},
            "labels": [],
            "created_at": created,
            "references": {"full": f"{project}!{iid}"},
        }

    mrs = {1: mr("demo/other", 1, "mallory")}
    reviewers_by_iid = {1: [{"user": {"username": "bob"}, "state": "unreviewed"}]}
    diffs_by_iid = {1: [{"new_path": "src/1.py", "old_path": "src/1.py", "diff": "+a\n"}]}

    real = gitlab.get_all, gitlab.get
    calls = {"n": 0}

    def get_all(path, **q):
        calls["n"] += 1
        if path == "merge_requests":
            ru = q.get("reviewer_username")
            return [m for m in mrs.values() if ru in {r["user"]["username"] for r in reviewers_by_iid[m["iid"]]}]
        if path.endswith("/diffs"):
            iid = int(path.split("/")[3])
            if iid == 1:
                raise urllib.error.HTTPError("url", 500, "boom", {}, None)  # bob's MR fails
            return diffs_by_iid.get(iid, [])
        return []

    def get(path, **q):
        iid = int(path.split("/")[3])
        return reviewers_by_iid.get(iid, []), {}

    gitlab.get_all, gitlab.get = get_all, get
    try:
        result = server.reviewer_load(caller="alice", caller_proof=server.sign("alice"))
    finally:
        gitlab.get_all, gitlab.get = real
        server._now = real_now

    by_username = {r["username"]: r for r in result["reviewers"]}
    # bob errored (his MR's diffs raised) and is skipped; alice has no reviews and appears with zeros.
    assert "bob" not in by_username
    assert by_username["alice"]["pending_reviews"] == 0


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
