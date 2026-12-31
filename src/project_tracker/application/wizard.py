"""Expand local wizard keys in memory and submit one ordinary project transaction."""
from copy import deepcopy

from project_tracker.infrastructure import db

from .editing import apply_rows
from .planning import load


def _identifiers(pid, table, rows):
    if not isinstance(rows, list) or len(rows) > 10_000:
        raise ValueError("Проверьте список этапов и задач")
    keys = {}
    for row in rows:
        if not isinstance(row, dict) or {"id", "project_id", "stage_id", "actual_start", "actual_finish"} & row.keys():
            raise ValueError("Мастер создаёт только новые записи без фактических дат")
        key = row.get("key")
        if not isinstance(key, str) or not key.strip() or len(key) > 128 or key in keys:
            raise ValueError("У каждой фазы и задачи должен быть уникальный ключ")
        keys[key] = db.digest([pid, table, key])[:32]
    return keys


def _tasks(rows, stages, tasks, pid):
    result = []
    for raw in rows:
        row = dict(raw)
        row.pop("key")
        stage = row.pop("stage", None)
        if stage is not None and stage not in stages:
            raise ValueError("Задача ссылается на отсутствующую фазу")
        row["project_id"] = pid
        row["stage_id"] = stages.get(stage)
        incoming = row.get("incoming", [])
        if not isinstance(incoming, list):
            raise ValueError("Укажите список предшественников")
        row["incoming"] = []
        for edge in incoming:
            if not isinstance(edge, dict) or edge.get("pred") not in tasks:
                raise ValueError("Предшественник отсутствует в новом проекте")
            row["incoming"].append(dict(edge, pred=tasks[edge["pred"]]))
        result.append(row)
    return result


def _template(c, action):
    """Copy the chosen structure by position. Never persist input IDs, dates or recipients."""
    if "template" not in action:
        return None
    choice = action["template"]
    if (not isinstance(choice,dict) or set(choice)!={"name","include_text"}
            or type(choice["include_text"]) is not bool or not isinstance(choice["name"],str)):
        raise ValueError("Проверьте параметры шаблона")
    name = " ".join(choice["name"].split())
    if not name or len(name)>120 or "\x00" in name:
        raise ValueError("Укажите название шаблона до 120 символов")
    key = db.digest(name.casefold())
    if db.meta(c,"template/"+key):
        raise ValueError("Шаблон с таким именем уже есть. Выберите другое имя.")
    if not action["stages"]:
        raise ValueError("Для шаблона нужна хотя бы одна фаза.")
    stages = {s["key"]:f"phase-{i}" for i,s in enumerate(action["stages"],1)}
    tasks = {s["key"]:f"task-{i}" for i,s in enumerate(action["tasks"],1)}
    phases = [dict(key=stages[s["key"]], title=s["title"].strip(),
                   notes=s.get("notes","") if choice["include_text"] else "")
              for s in action["stages"]]
    jobs = []
    for row in action["tasks"]:
        if row.get("stage") not in stages or row.get("kind","work") != "work":
            raise ValueError("В шаблон мастера входят работы внутри выбранных фаз.")
        jobs.append(dict(key=tasks[row["key"]], stage=stages[row["stage"]], title=row["title"].strip(),
                         description=row.get("description","") if choice["include_text"] else "",
                         duration=row.get("duration"),
                         incoming=[dict(pred=tasks[e["pred"]],lag=e.get("lag",0)) for e in row.get("incoming",[])]))
    return dict(id=key, name=name, stages=phases, tasks=jobs)


def prepare(editor, c, action, token):
    if (set(action) - {"template"} != {"kind", "version", "project", "stages", "tasks", "baseline"}
            or type(action["baseline"]) is not bool
            or not isinstance(action["project"], dict) or "id" in action["project"]):
        raise ValueError("Проверьте параметры мастера создания проекта")
    if type(action["version"]) is not int or action["version"] != db.meta(c, "version", 0):
        raise ValueError("Версия устарела. Сверьте изменения перед созданием проекта.")
    pid = db.digest(action)[:32]
    stage_ids = _identifiers(pid, "stages", action["stages"])
    task_ids = _identifiers(pid, "tasks", action["tasks"])
    stages, seen = [], set()
    for position, raw in enumerate(action["stages"], 1):
        row = dict(raw, project_id=pid, sort_order=position)
        row.pop("key")
        title = " ".join(row["title"].casefold().split())
        if title in seen:
            raise ValueError("Фаза уже добавлена. Проверьте имена и порядок фаз.")
        seen.add(title)
        stages.append(row)
    tasks = _tasks(action["tasks"], stage_ids, task_ids, pid)
    state = load(c)
    old, now = deepcopy(state), editor.clock.now()
    warnings = []
    for table, rows, ids in (
        ("projects", [action["project"]], [pid]),
        ("stages", stages, list(stage_ids.values())),
        ("tasks", tasks, list(task_ids.values())),
    ):
        _, messages = apply_rows(state, table, rows, ids, now, editor.clock)
        warnings.extend(messages)
    project = state["projects"][pid]
    if not project.get("goal", "").strip():
        warnings.append("Не заполнена цель проекта.")
    if not project.get("dri"):
        warnings.append("Не назначен ответственный за проект.")
    if not project.get("target_date"):
        warnings.append("Не указан целевой дедлайн.")
    if not tasks:
        warnings.append("Без задач нельзя рассчитать финиш проекта.")
    titles = {}
    for key in task_ids.values():
        row = state["tasks"][key]
        titles[key] = row["title"]
        missing = []
        if not row.get("dri"):
            missing.append("ответственный")
        if not row.get("anchor"):
            missing.append("дата начала")
        if row.get("duration") is None:
            missing.append("длительность")
        if missing:
            warnings.append(f"«{row['title']}» — не заполнены поля «{'», «'.join(missing)}».")
    reusable = _template(c, action)
    if reusable:
        warnings.append("Будет создан шаблон «" + reusable["name"] + "» без назначений и дат.")
    result = editor.finish(c, action, token, old, state, now, "projects", [pid], pid, warnings,
                           baseline=action["baseline"])
    if token is not None and reusable:
        key = reusable["id"]
        db.save(c,"template/"+key,reusable)
        db.audit(c,now,pid,"templates/"+key,"create_template",dict(project=pid))
    return dict(result, titles=titles)
