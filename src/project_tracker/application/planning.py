"""Commands are evaluated twice. A digest binds confirmation to the exact preview."""
import json
import uuid
from copy import deepcopy
from project_tracker.domain.calendar import Calendar
from project_tracker.domain.records import CANCELLED, DONE, day, validate_task
from project_tracker.domain.graph import current
from project_tracker.infrastructure import db

PLAN_FIELDS = ("id", "project_id", "kind", "anchor", "duration", "needs_resolution")


def active_edges(c, tasks):
    # Stored foreign keys survive a trash/restore cycle. Only live endpoints participate.
    return [dict(r) for r in c.exec_driver_sql(
        "SELECT * FROM edges ORDER BY project_id,succ,pred").mappings()
        if r["pred"] in tasks and r["succ"] in tasks]


def load(c):
    state = {k: {v["id"]: v for v in db.rows(c, k)} for k in db.TABLES}
    state["edges"] = active_edges(c, state["tasks"])
    for note in state["notes"].values():
        if note.get("project_id") and note["project_id"] not in state["projects"]:
            note["project_id"] = None
    state["settings"] = db.meta(c, "settings", {})
    return state


def project_tasks(state, pid):
    return [t for t in state["tasks"].values() if t.get("project_id") == pid]


def contributes(task):
    return (task.get("status") != CANCELLED
            and (not task.get("archived") or task.get("status") == DONE))


def project_totals(plan, tasks):
    """Recompute the live scope without removing vertices or changing saved revisions."""
    included = [plan["rows"][t["id"]] for t in tasks if contributes(t)]
    return dict(plan, finish=max((r["finish"] for r in included if r["finish"]), default=None),
                incomplete=not included or any(r["unresolved"] for r in included))


def snapshot(state, pid):
    project = state["projects"][pid]
    tasks = project_tasks(state, pid)
    edges = sorted((e for e in state["edges"] if e["project_id"] == pid),
                   key=lambda e: (e["succ"], e["pred"]))
    calendar = Calendar.from_dict(project.get("calendar"))
    rows = current(tasks, edges, calendar)
    plan = dict(calendar=calendar.to_dict(), edges=edges, rows=rows,
                tasks={t["id"]: {k:t[k] for k in PLAN_FIELDS if k in t} for t in tasks})
    return project_totals(plan, tasks)


def edit_plan(state, action):
    pid = action["project_id"]
    project = state["projects"][pid]
    if "calendar" in action:
        cal = Calendar.from_dict(action["calendar"]).to_dict()
        cal["version"] = project["calendar"].get("version",1) + 1
        project["calendar"] = cal
    cal = Calendar.from_dict(project["calendar"])
    changes = {}
    replace = set()
    new_edges = []
    for edit in action.get("edits", []):
        key = edit["id"]
        if key in changes or state["tasks"].get(key, {}).get("project_id") != pid:
            raise ValueError("Задача отсутствует, повторяется или принадлежит другому проекту")
        if set(edit) - {"id","duration","anchor","incoming","finish","kind"}:
            raise ValueError("Неизвестное поле плана")
        changes[key] = edit
        t = state["tasks"][key]
        if "anchor" in edit:
            day(edit["anchor"])
        for field in ("anchor","duration","kind"):
            if field in edit:
                t[field] = edit[field]
        if "incoming" in edit:
            if not isinstance(edit["incoming"],list):
                raise ValueError("Проверьте список зависимостей")
            replace.add(key)
            t.pop("needs_resolution", None)
            for edge in edit["incoming"]:
                if set(edge) - {"pred","lag"}:
                    raise ValueError("Допустима только связь FS")
                new_edges.append(dict(project_id=pid,pred=edge["pred"],succ=key,lag=edge.get("lag",0)))
    state["edges"] = [e for e in state["edges"] if not
                      (e["project_id"] == pid and e["succ"] in replace)] + new_edges
    resized = {k:e["finish"] for k,e in changes.items() if "finish" in e}
    if resized:
        edges = [e for e in state["edges"] if e["project_id"] == pid]
        rows = current(project_tasks(state,pid), edges, cal, ends=resized)
        for key, finish in resized.items():
            state["tasks"][key]["duration"] = cal.duration(day(rows[key]["start"]),day(finish))


def latest(c, pid, kind="current"):
    row = c.exec_driver_sql("SELECT id,base,kind,payload FROM plans WHERE project_id=? AND kind=? ORDER BY id DESC LIMIT 1",
                            (pid,kind)).first()
    return dict(id=row.id,base=row.base,kind=row.kind,plan=json.loads(row.payload)) if row else None


def revision(c, pid, kind, base, stamp, plan):
    return c.exec_driver_sql("INSERT INTO plans(project_id,kind,base,stamp,hash,payload) VALUES(?,?,?,?,?,?)",
                             (pid,kind,base,stamp.isoformat(),db.digest(plan),db.encode(plan))).lastrowid


def persist(c, old, state, now, run, reason):
    for table in db.TABLES:
        for key, item in state[table].items():
            prior = old[table].get(key, {})
            if prior != item:
                db.put(c,table,item)
                changes = {k:[prior.get(k),item.get(k)] for k in
                           ("status","dri","anchor","duration","actual_start","actual_finish","remaining",
                            "due_date","control_date","progress","archived","active","stage_id","converted_id","note_id")
                           if prior.get(k) != item.get(k)}
                db.audit(c,now,run,table+"/"+key,reason,changes)
    if state["edges"] != old["edges"]:
        def values(s):
            return {(e["project_id"], e["pred"], e["succ"], e["lag"]) for e in s["edges"]}
        prev, new = values(old), values(state)
        for e in sorted(prev-new):
            c.exec_driver_sql("DELETE FROM edges WHERE project_id=? AND pred=? AND succ=?",e[:3])
        for e in sorted(new-prev):
            c.exec_driver_sql("INSERT INTO edges VALUES(?,?,?,?)",e)
        db.audit(c,now,run,"edges",reason,dict(removed=sorted(prev-new),added=sorted(new-prev)))


class Planner:
    def __init__(self, store, clock):
        self.store = store
        self.clock = clock

    def preview(self, action):
        with self.store.uow(read=True) as c:
            return self._execute(c,action,None)

    def confirm(self, action, token):
        if not isinstance(token,str) or not token:
            raise ValueError("Требуется предварительный просмотр")
        with self.store.uow() as c:
            return self._execute(c,action,token)

    def _execute(self, c, action, token):
        try:
            return self._prepare(c, action, token)
        except (KeyError, TypeError, AttributeError, OverflowError) as exc:
            raise ValueError("Проверьте формат команды и ссылки на записи") from exc

    def _prepare(self, c, action, token):
        state = load(c)
        old = deepcopy(state)
        pid, kind = action.get("project_id"), action.get("kind")
        allowed = {"plan":{"edits","calendar"}, "actual":{"edits"}, "baseline":set(),
                   "recovery":{"edits","calendar","from_forecast"}, "discard":set(),
                   "approve":set(), "undo":set()}
        if (pid not in state["projects"] or kind not in allowed or
                set(action) - allowed[kind] - {"kind","project_id"}):
            raise ValueError("Неизвестная команда или проект")
        if not isinstance(action.get("edits",[]),list):
            raise ValueError("Ожидается список изменений")
        before = snapshot(old,pid)
        now = self.clock.now()
        today = local_day(state,pid,self.clock)
        reason = kind
        scenario = {}
        if kind == "plan":
            edit_plan(state,action)
            reason = "calendar_changed" if "calendar" in action else "plan_edited"
        elif kind == "actual":
            edit_actual(state,pid,action["edits"],today)
            reason = "actual_edited"
        elif kind == "baseline":
            if before["incomplete"]:
                raise ValueError("Сначала заполните план и устраните неопределённости")
        else:
            from .recovery import prepare
            scenario = prepare(c,state,action,now)
        if kind in ("plan", "recovery", "approve", "undo"):
            # A plan operation must not invalidate previously recorded facts.
            for task in project_tasks(state, pid):
                prior = old["tasks"][task["id"]]
                if (task.get("kind") != prior.get("kind")
                        or (task.get("kind") == "milestone" and task.get("duration") != prior.get("duration"))):
                    validate_change(task, prior, today)
        after = scenario.get("plan") or snapshot(state,pid)
        fc = calculate(state,pid,after,today)
        version = db.meta(c,"version",0)
        warnings = []
        for key,row in fc["rows"].items():
            task, dates = state["tasks"][key], after["rows"][key]
            observed = task.get("actual_start") or task.get("actual_finish")
            if (row.get("conflict") or (not task.get("handover") and observed and dates["start"] and dates["start"] > observed)
                    or (task.get("archived") and any(e["pred"]==key for e in after["edges"]))):
                warnings.append(key)
        result = dict(before=before,after=after,version=version,forecast=fc,
                      conflicts=warnings,as_of=today.isoformat(),
                      remaining={k:t.get("remaining") for k,t in state["tasks"].items()
                                 if t.get("remaining") != old["tasks"][k].get("remaining")})
        result["differences"] = differences(before,after)
        result["token"] = db.digest([action,result])
        if token is None:
            return result
        if token != result["token"]:
            raise ValueError("Предпросмотр устарел, проверьте изменения снова")
        run = uuid.uuid4().hex
        prev = latest(c,pid)
        base = prev["id"] if prev else 0
        if kind in ("recovery","discard"):
            if not base:
                base = revision(c,pid,"current",None,now,before)
            revision(c,pid,kind,base,now,after if kind=="recovery" else {})
            db.save(c,"version",version+1)
            return result
        if not base:
            base = revision(c,pid,"current",None,now,before)
        persist(c,old,state,now,run,reason)
        key = base
        if kind in ("plan","approve","undo"):
            from .handover import freeze
            freeze(c, pid, base, before, now, run)
            key = revision(c,pid,"current",base,now,after)
            audit_cascade(c,pid,before,after,key,now,today,run,reason)
            if kind == "approve":
                revision(c,pid,"discard",scenario["source"],now,{})
        if kind == "baseline":
            revision(c,pid,"baseline",base,now,before)
        db.audit(c,now,run,"projects/"+pid,reason,dict(base=base,revision=key,conflicts=warnings))
        record_forecast(c,state,pid,fc,key,now,today,run,reason,after)
        db.save(c,"version",version+1)
        return result

    def recalculate(self):
        with self.store.uow() as c:
            return self.refresh(c,load(c))

    def refresh(self,c,state):
        result = {}
        now, run = self.clock.now(), uuid.uuid4().hex
        for pid in state["projects"]:
            plan = snapshot(state,pid)
            today = local_day(state,pid,self.clock)
            current_plan = latest(c,pid)
            base = current_plan["id"] if current_plan else revision(c,pid,"current",None,now,plan)
            fc = calculate(state,pid,plan,today)
            record_forecast(c,state,pid,fc,base,now,today,run,"as_of_advanced",plan)
            result[pid] = fc
        from .events import standalone_events
        standalone_events(c,state,now,self.clock.today(state["settings"].get("zone","")))
        return result


def local_day(state,pid,clock):
    return clock.today(state["projects"][pid].get("zone") or state["settings"].get("zone",""))


def validate_change(task, prior, today):
    """Validate a task and return the date to check against FS after all batch edits."""
    legacy = prior.get("status") == DONE and not prior.get("actual_finish")
    validate_task(task, today, legacy=legacy)
    observed = day(task.get("actual_start") or task.get("actual_finish"))
    if observed and any(task.get(k) != prior.get(k) for k in ("actual_start", "actual_finish")):
        return observed
    if not observed and task["status"] == "В работе" and prior.get("status") != task["status"]:
        # A status change must respect availability without inventing a historical start.
        return today
    return None


def edit_actual(state,pid,edits,today):
    from project_tracker.domain.forecast import validate_start
    seen = set()
    check = []
    for patch in edits:
        key = patch["id"]
        t = state["tasks"][key]
        if (key in seen or t.get("project_id")!=pid or set(patch) -
                {"id","actual_start","actual_finish","remaining","progress","status","archived"}):
            raise ValueError("Недопустимое изменение факта")
        seen.add(key)
        if "archived" in patch and type(patch["archived"]) is not bool:
            raise ValueError("Некорректный признак архива")
        prior = t.copy()
        t.update(patch)
        if t.get("actual_start") != prior.get("actual_start"):
            t.pop("handover", None)
        when = validate_change(t, prior, today)
        if when:
            check.append((key,when))
    if check:
        plan, tasks = snapshot(state,pid), project_tasks(state,pid)
        for key,when in check:
            validate_start(plan,tasks,key,when)


def calculate(state,pid,plan,today):
    from project_tracker.domain.forecast import forecast
    project = state["projects"][pid]
    tasks = project_tasks(state,pid)
    return forecast(plan,tasks,today,project.get("target_date"))


def record_forecast(c,state,pid,fc,base,now,today,run,reason,plan):
    from .events import project_events
    project = state["projects"][pid]
    calendar = project["calendar"].get("version",1)
    zone = project.get("zone") or state["settings"].get("zone","")
    payload = dict(fc,zone=zone,calendar_version=calendar)
    prior = c.exec_driver_sql("SELECT id,hash,payload,base,as_of FROM forecasts WHERE project_id=? ORDER BY id DESC LIMIT 1",
                              (pid,)).first()
    fingerprint = db.digest(payload)
    if prior and (prior.hash,prior.base,prior.as_of)==(fingerprint,base,today.isoformat()):
        project_events(c,state,pid,plan,fc,payload,base,prior.id,now,today,run,reason)
        return prior.id
    old = json.loads(prior.payload)["rows"] if prior else {}
    key = c.exec_driver_sql("""INSERT INTO forecasts(project_id,base,as_of,stamp,hash,payload)
                            VALUES(?,?,?,?,?,?)""", (pid,base,today.isoformat(),now.isoformat(),
                            fingerprint,db.encode(payload))).lastrowid
    for task,row in fc["rows"].items():
        if old.get(task)!=row:
            db.audit(c,now,run,"tasks/"+task,"forecast_diff",
                     dict(old=old.get(task),new=row,reason=reason,base=base,revision=key,
                          calendar=calendar,as_of=today.isoformat(),zone=zone))
    project_events(c,state,pid,plan,fc,json.loads(prior.payload) if prior else {},
                   base,key,now,today,run,reason)
    return key

def differences(before, after):
    """Explain every affected row even when slack absorbs the scheduling impact."""
    if not after:
        return {}
    before = before or {"rows":{}, "tasks":{}, "edges":[]}
    def parents(plan):
        result = {}
        for e in plan["edges"]:
            result.setdefault(e["succ"],{})[e["pred"]] = e["lag"]
        return result
    prev, new = parents(before), parents(after)
    result = {}
    for key,row in after["rows"].items():
        reasons = []
        old, task = before["tasks"].get(key,{}), after["tasks"][key]
        if not old:
            reasons.append("Новая работа" if task.get("kind")!="milestone" else "Новая веха")
        else:
            if old.get("anchor")!=task.get("anchor"):
                reasons.append("Изменён запрошенный старт")
            if old.get("duration")!=task.get("duration"):
                reasons.append(f"Длительность {old.get('duration') or '—'} → {task.get('duration', '—')}")
            if prev.get(key)!=new.get(key):
                reasons.append("Изменены зависимости")
        if before["rows"].get(key)!=row and not reasons:
            reasons.append("Пересчёт календаря" if before.get("calendar")!=after["calendar"] else "Изменился предшественник")
        if reasons:
            result[key] = reasons
    return result

def audit_cascade(c, pid, before, after, key, now, today, run, reason):
    """Retain Current-only movement even where today's Forecast absorbs it."""
    for task, flags in differences(before,after).items():
        prior = before["rows"].get(task) if before else None
        row = after["rows"][task]
        if prior != row:
            db.audit(c,now,run,"tasks/"+task,"current_diff",
                     dict(old=prior,new=row,reason=reason,revision=key,as_of=today.isoformat(),
                          calendar=after["calendar"]["version"],project=pid,explanation=flags))
