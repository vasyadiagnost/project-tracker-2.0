import {useState} from 'react'
import {Filter, AlertCircle, X, Users, CalendarDays} from 'lucide-react'
import {dateText as dt, nameOf, type Row, type State, type Open, type Preview} from './types'
import {Empty,TaskList} from './ui'

type Props={state:State,open:Open,preview:Preview,tasks:Row[],pid:string}
export function Kanban({state,open,preview,tasks}:Props){
 const [target,over]=useState('')
 const move=(task:Row,status:string)=>{
  if(task.status===status)return
  if(status==='Выполнена'||task.actual_finish){
   open('tasks',{...task,requested_status:status})
   return
  }
  preview({kind:'save',table:'tasks',data:{id:task.id,status},version:state.version})
 }
 return <section className="kanban">
 {state.statuses.map((status,i)=>{
  const work=tasks.filter(t=>t.status===status)
  return <div key={status} className={'lane '+(target===status?'target':'')}
    onDragOver={e=>{if(e.dataTransfer.types.includes('application/x-project-task')){e.preventDefault();over(status)}}}
    onDragLeave={()=>over('')} onDrop={e=>{
     e.preventDefault();over('')
     const task=tasks.find(t=>t.id===e.dataTransfer.getData('application/x-project-task'))
     if(task)move(task,status)
    }}>
   <div className="lane-head"><i style={{background:['#8d99ac','#2a8ae2','#e9a03a','#806acd','#1eab92','#8a7d75'][i]}}/>{status}<span>{work.length}</span></div>
   {work.map(t=><article key={t.id} data-id={t.id} className="kanban-card" draggable
     onDragStart={e=>{e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('application/x-project-task',t.id)}} onDragEnd={()=>over('')}>
     <button onClick={()=>open('tasks',t)} className="w-full text-left">
     <strong>{t.title}</strong><small>{nameOf(state,t.dri)}</small>
     <div className="row"><span className={t.overdue?'danger':''}><CalendarDays size={14}/>{dt(t.finish,true)}</span>{t.risk&&<AlertCircle size={15} className="amber" aria-label="Есть риск"/>}</div>
     {t.next_step&&<p>{t.next_step}</p>}</button>
     <select aria-label={'Статус работы '+t.title} value={t.status} onChange={e=>move(t,e.target.value)}>
     {state.statuses.map(v=><option key={v}>{v}</option>)}</select>
    </article>)}
  </div>
 })}
 </section>
}

export function Registry({state,tasks,pid,open,preview,scope,filter}:Props&{scope:string,filter:(s:string)=>void}){
 const [fields,set]=useState<Record<string,string>>({})
 const [checked,choose]=useState<string[]>([]),[batch,toggle]=useState(false)
 const [status,change]=useState(''),[dri,assign]=useState('')
 const visible=tasks.filter(t=>Object.entries(fields).every(([k,v])=>!v||
    (k==='risk'?Boolean(t.risk)===(v==='yes'):k==='until'?t.finish&&t.finish<=v:
    k==='from'?t.finish&&t.finish>=v:t[k]===v)))
 const selected=visible.filter(t=>checked.includes(t.id))
 const attr=(k:string)=>({value:fields[k]||'',onChange:(e:{target:{value:string}})=>set({...fields,[k]:e.target.value})})
 function select(k:string,label:string,rows:Row[]){
  return <select aria-label={label} {...attr(k)}><option value="">{label}</option>{rows.map(r=><option key={r.id} value={r.id}>{r.name||r.title}</option>)}</select>
 }
 function submit(archive=false){
  preview({kind:'batch',version:state.version,table:'tasks',data:selected.map(t=>({id:t.id,
    ...(archive?{archived:true}:{...(status?{status}:{}),...(dri?{dri}:{})})}))})
 }
 return <section className="panel">
 <div className="panel-head"><h2>Реестр · {visible.length}</h2>
 <div className="actions"><button className="link" onClick={()=>toggle(!batch)}>{batch?'Завершить выбор':'Выбрать несколько'}</button>
 <select aria-label="Показать задачи" value={scope} onChange={e=>filter(e.target.value)}>
 {scope==='single'&&<option value="single">Отдельные задачи</option>}
 {Object.entries({all:'Все задачи',active:'Активные',overdue:'Просроченные',today:'Сегодня',blocked:'Заблокированные',stuck:'Зависшие',red:'Красная зона',soon:'Скоро',waiting:'Ждём ответ',review:'На проверке',archive:'Архив'}).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></div></div>
 <div className="filters"><Filter size={16}/>
 {!pid&&scope!=='single'&&select('project_id','Все проекты',state.projects)}
 {scope!=='single'&&select('stage_id','Все фазы',state.stages.filter(t=>!(pid||fields.project_id)||t.project_id===(pid||fields.project_id)))}
 {select('status','Все статусы',state.statuses.map(v=>({id:v,title:v})))}
 {select('dri','Все ответственные',state.contacts)}
 {select('risk','Все риски',[{id:'yes',title:'С риском'},{id:'no',title:'Без риска'}])}
 <label>С <input aria-label="Срок от" type="date" {...attr('from')}/></label>
 <label>по <input aria-label="Срок до" type="date" {...attr('until')}/></label>
 <button className="icon" aria-label="Сбросить фильтры" onClick={()=>{set({});filter('all')}}><X/></button></div>
 {batch&&<div className="filters"><label><input type="checkbox" checked={!!visible.length&&selected.length===visible.length} onChange={e=>choose(e.target.checked?visible.map(t=>t.id):[])}/>Выбрано {selected.length}</label>
 <select aria-label="Назначить" value={dri} onChange={e=>assign(e.target.value)}><option value="">Сохранить ответственных</option>{state.contacts.filter(c=>c.active).map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select>
 <select aria-label="Сменить статус" value={status} onChange={e=>change(e.target.value)}><option value="">Сохранить статусы</option>{state.statuses.filter(v=>v!=='Выполнена').map(v=><option key={v}>{v}</option>)}</select>
 <button className="btn" disabled={!selected.length||(!dri&&!status)} onClick={()=>submit()}>Применить</button>
 <button className="btn" disabled={!selected.length} onClick={()=>submit(true)}>В архив</button></div>}
 {!visible.length?<Empty title="Задач нет" description="Добавьте работу или измените фильтр."/>:batch?visible.map(t=><label key={t.id} className="list-row">
 <input type="checkbox" checked={checked.includes(t.id)} onChange={e=>choose(e.target.checked?[...checked,t.id]:checked.filter(k=>k!==t.id))}/>{t.title}</label>):<TaskList tasks={visible} state={state} open={open} preview={preview}/>}
 </section>
}
const roles:Row={dri:'Ответственный',co_executor:'Соисполнитель',controller:'Контролёр',initiator:'Инициатор'}
export function Workload({state:s,open}:{state:State,open:Open}){
 const byId=new Map(s.tasks.map(t=>[t.id,t]))
 return <div className="workload">
 <p>Пересечения учитывают плановые интервалы ответственных и соисполнителей. Для оценки загрузки в процентах нужны данные о трудозатратах и доступности.</p>
 {s.contacts.map(c=>{
  const load=s.workload[c.id]
  return <section key={c.id} className="panel">
  <div className="panel-head"><h2>{c.name}</h2><span className="status"><Users size={16}/>Назначений · {load.assignments.length}</span></div>
  {load.overlaps.map((r:Row,i:number)=><div className="notice" key={i}>Одновременно {r.count} работы · {dt(r.start,true)} – {dt(r.finish,true)}</div>)}
  {load.assignments.map((a:Row)=><button key={a.task_id} className="list-row" onClick={()=>open('tasks',byId.get(a.task_id))}><strong className="grow text-left">{byId.get(a.task_id)?.title}</strong>
  <span>{a.roles.map((r:string)=>roles[r]).join(', ')}</span>
  <small>{a.start?dt(a.start,true)+' – '+dt(a.finish,true):'Без интервала'}</small></button>)}</section>
 })}
 </div>
}
