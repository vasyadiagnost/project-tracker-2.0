"""Free text notes never participate in the schedule."""
from copy import deepcopy
from project_tracker.infrastructure.db import digest
from .editing import apply_rows
from .planning import load


def prepare_note(editor,c,action,token):
    old = load(c)
    state = deepcopy(old)
    now = editor.clock.now()
    is_task = action["kind"]=="convert"
    fields = {"kind","data","version"} | (set() if is_task else {"table"})
    data = action["data"]
    if set(action)!=fields or not isinstance(data,dict):
        raise ValueError("Недопустимая команда заметки")
    key = data.get("id")
    note = state["notes"].get(key)
    if (is_task or "id" in data) and not note:
        raise ValueError("Заметка не найдена")
    new_id = digest(action)[:32]
    if is_task:
        if set(data)-{"id","dri","due_date","title","notify"} or note.get("converted_id"):
            raise ValueError("Проверьте параметры. Заметку можно преобразовать только один раз.")
        task = dict(title=data.get("title") or note.get("title") or note["text"].strip().splitlines()[0][:255],
                    description=note["text"],due_date=data.get("due_date"),dri=data.get("dri","me"))
        if "notify" in data:
            task["notify"] = data["notify"]
        apply_rows(state,"tasks",[task],[new_id],now,editor.clock)
        state["tasks"][new_id]["note_id"]=key
        note.update(converted_id=new_id,updated_at=now.isoformat(),archived=True)
        return editor.finish(c,action,token,old,state,now,"tasks",[new_id],None,
                             ["Исходная заметка сохранится в архиве со ссылкой на задачу."])
    if set(data)-{"id","text","title","project_id","archived"}:
        raise ValueError("Проверьте поля заметки")
    if not note:
        note = dict(id=new_id,title="",text="",archived=False,created_at=now.isoformat())
        if new_id in state["notes"]:
            raise ValueError("Запись уже существует")
    note.update(data,updated_at=now.isoformat())
    if (not isinstance(note["text"],str) or not note["text"].strip() or len(note["text"])>100_000
            or not isinstance(note["title"],str) or len(note["title"])>255
            or type(note["archived"])!=bool or "\x00" in note["text"]+note["title"]):
        raise ValueError("Укажите текст заметки до 100 000 знаков и заголовок до 255 знаков")
    if note.get("project_id") is not None and note["project_id"] not in state["projects"]:
        raise ValueError("Проект не найден")
    state["notes"][note["id"]]=note
    return editor.finish(c,action,token,old,state,now,"notes",[note["id"]],None,[])
