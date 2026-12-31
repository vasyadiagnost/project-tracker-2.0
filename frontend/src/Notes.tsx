import {useState} from 'react'
import {ArrowRight, Archive, NotebookPen, X} from 'lucide-react'
import type {State,Row,Preview,Open} from './types'
import {Empty} from './ui'
export function Notes({items,open}:{items:Row[],open:Open}){
 if(!items.length)return <Empty title="Нет заметок" action={()=>open('notes')} label="Новая заметка"/>
 return <div className="project-grid">{items.map(n=>
 <button key={n.id} onClick={()=>open('notes',n)} className="panel note">
 <div className="row"><NotebookPen size={18}/><small>{new Date(n.updated_at).toLocaleString('ru')}</small></div>
 {n.title&&<h3>{n.title}</h3>}<p>{n.text}</p>{n.converted_id&&<small>Преобразована в задачу</small>}</button>)}</div>
}
export function NoteForm({state,initial,preview,close,open}:{state:State,initial:Row,preview:Preview,close:()=>void,open:Open}){
 const [data,set]=useState<Row>(()=>({title:'',text:'',...initial}))
 const [version]=useState(state.version)
 const [task,convert]=useState(false)
 const [notify,setNotify]=useState(true)
 const converted=data.converted_id&&state.tasks.find(t=>t.id===data.converted_id)
 const [due,setDue]=useState(''),[dri,assign]=useState('me')
 const save=(archived:boolean)=>preview({kind:'save',table:'notes',version,data:{...(data.id?{id:data.id}:{}),title:data.title,text:data.text,project_id:data.project_id||null,archived}})
 return <form className="review" onSubmit={e=>{e.preventDefault(); if(task)preview({kind:'convert',version,data:{id:data.id,title:data.title,dri,due_date:due,notify}});else save(!!data.archived)}}>
 <div className="row"><h2>{task?'Создать задачу из заметки':data.id?'Заметка':'Новая заметка'}</h2><button type="button" className="icon" aria-label="Закрыть" onClick={close}><X/></button></div>
 <label>Заголовок<input className="w-full" maxLength={255} value={data.title} onChange={e=>set({...data,title:e.target.value})}/></label>
 <label>Текст заметки<textarea rows={6} required readOnly={task} className="w-full" value={data.text} onChange={e=>set({...data,text:e.target.value})}/></label>
 {task?<div className="actions"><label>Срок <input required type="date" value={due} onChange={e=>setDue(e.target.value)}/></label>
 <label>Ответственный <select value={dri} onChange={e=>assign(e.target.value)}>{state.contacts.filter(c=>c.active).map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label></div>
 :<label>Проект <select value={data.project_id||''} onChange={e=>set({...data,project_id:e.target.value})}><option value="">Без проекта</option>{state.projects.map(p=><option key={p.id} value={p.id}>{p.title}</option>)}</select></label>}
 {task&&<label className="flex items-center gap-2"><input type="checkbox" checked={notify} onChange={e=>setNotify(e.target.checked)}/>Разрешить уведомления участникам</label>}
 <div className="actions">
 {data.id&&!task&&<><button type="button" className="btn" onClick={()=>save(!data.archived)}><Archive/>{data.archived?'Вернуть':'В архив'}</button>
 {data.converted_id?<button className="btn" type="button" disabled={!converted} onClick={()=>open('tasks',converted)}>{converted?'К задаче':'Задача в корзине'}</button>:<button type="button" className="btn" disabled={initial.text!==data.text} onClick={()=>convert(true)}><ArrowRight/>Преобразовать в задачу</button>}</>}
 {initial.text!==data.text&&data.id&&<small>Сначала сохраните изменения текста</small>}
 <button type="submit" className="primary">{task?'Создать задачу':'Сохранить'}</button></div>
 </form>
}
