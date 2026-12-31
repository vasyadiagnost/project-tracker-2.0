import {useRef,useEffect,useState} from 'react'
import type {ReactNode} from 'react'
import {ArrowRight, X, Check, AlertTriangle, ChevronRight, Plus, FolderOpen, Flag} from 'lucide-react'
import {dateText as dt,nameOf, type Row,type State,type Open,type Preview} from './types'

export function Modal({label,close,children}:{label:string,close:()=>void,children:ReactNode}){
 const ref=useRef<HTMLDialogElement>(null)
 useEffect(()=>{const d=ref.current!;d.showModal();return ()=>d.close()},[])
 return <dialog ref={ref} aria-label={label} onCancel={e=>{e.preventDefault();close()}}>{children}</dialog>
}
export function Empty({title,description,action,label}:{title:string,description?:string,action?:()=>void,label?:string}){
 return <div className="empty"><div className="empty-icon"><FolderOpen size={26}/></div>
 <h3>{title}</h3>{description&&<p>{description}</p>}{action&&<button className="btn" onClick={action}><Plus/>{label}</button>}</div>
}
export function TaskList({tasks,state,open,preview}:{tasks:Row[],state:State,open:Open,preview?:Preview}){
 return <div className="tasks">{tasks.map(t=>{
 const project=state.projects.find(p=>p.id===t.project_id)
 return <div key={t.id} className="task-item"><button onClick={()=>open('tasks',t)} className="task-row">
 <span className={'dot '+(t.overdue?'danger':t.blocked?'amber':'')}/>
 <span className="task-title"><strong title={t.title}>{t.title}</strong><small>{[project?.title||'Отдельная задача',nameOf(state,t.dri),t.next_step].filter(Boolean).join(' · ')}</small>{!!t.signals?.length&&<small title={t.signals.join(' · ')} className={t.overdue?'danger':''}>{t.signals.join(' · ')}</small>}</span>
 <span className="status">{t.status}</span>
 <span className={'date '+(t.overdue?'danger':'')}>{dt(t.finish,true)}{t.overdue>0&&<small>+{t.overdue} дн.</small>}</span>
 <ChevronRight size={16}/></button>
 {t.active&&preview&&<button className="link task-check" title={'Завершить · '+t.title}
 onClick={()=>preview({kind:'complete',table:'tasks',version:state.version,data:{id:t.id}})}><Check size={16}/>Выполнено</button>}</div>})}</div>
}
export function PreviewModal({state,data,close,confirm,busy}:{state:State,data:Row,close:()=>void,confirm:()=>void,busy:boolean}){
 const [offset,shift]=useState(0)
 const [accepted,setAccepted]=useState<string|null>(null)
 if(data.action?.kind==='empty_trash'&&data.purge){
  const p=data.purge, stale=data.version!==state.version, checked=accepted===data.token
  return <Modal label="Очистить корзину" close={()=>{if(!busy)close()}}><div className="review">
   <h2>Очистить корзину?</h2>
   <p>Будут удалены все объекты общей корзины, включая вложенные задачи и фазы.</p>
   <div className="handover">Проектов · {p.projects}　Фаз · {p.stages}　Задач · {p.tasks}　Связей · {p.edges}</div>
   {p.notes>0&&<p>Заметки сохранятся. Связи с удалёнными объектами будут сняты у {p.notes} заметок.</p>}
   <p>Сначала приложение создаст и проверит резервную копию «Перед изменением». Если это не удастся, корзина останется без изменений.</p>
   <p className="notice">После очистки можно вернуть данные только восстановлением всей базы из копии в разделе «Настройки → Резервные копии». При этом более поздние изменения будут заменены.</p>
   <p>Сведения об удалённых объектах могут остаться в истории, версиях планов, прогнозах, уведомлениях и резервных копиях.
    {p.identities>0&&' Для связи с историей сохранятся служебные идентификаторы проектов.'}</p>
   {stale&&<p className="error" role="alert">Данные изменились. Закройте окно и проверьте корзину заново.</p>}
   {data.error&&<p className="error" role="alert">{data.error}</p>}
   <label><input type="checkbox" checked={checked} disabled={busy||stale}
    onChange={e=>setAccepted(e.target.checked?data.token:null)}/> Понимаю, что восстановление отдельных объектов из корзины станет недоступно.</label>
   <div className="actions"><button className="btn" disabled={busy} onClick={close}>Отмена</button>
    <button className="primary" style={{background:'#ad3039',color:'white'}} disabled={busy||stale||!checked}
     onClick={confirm}>{busy?'Проверка копии и очистка…':'Очистить корзину'}</button></div>
  </div></Modal>
 }
 const changes:string[]=Object.keys(data.differences||{})
 const labels:Record<string,string>={baseline:'Зафиксировать новую версию первоначального плана',discard:'Закрыть антикризисный черновик без принятия',approve:'Принять антикризисный план как актуальный',recovery:'Сохранить только антикризисный черновик',undo:'Восстановить предыдущую версию плана и пересчитать прогноз',plan:'Изменить актуальный план',convert:'Создать отдельную задачу из заметки'}
 const source=data.transfer?.source==='yandex'?'Яндекса':'Google'
 const summary=data.impact?(data.action.kind==='trash'?'Переместить в корзину':'Восстановить из корзины')+' · '+data.impact.title:
 data.completed?'Выполнено · '+titleOfTask(data.action.data.id):data.transfer?'Перенести срок из '+source+' · '+data.transfer.title:labels[data.action?.kind]||data.summary
 function titleOfTask(id:string){return state.tasks.find(t=>t.id===id)?.title||''}
 const titles=new Map(state.tasks.map(t=>[t.id,t.title]))
 const title=(k:string)=>titles.get(k)||data.titles?.[k]||k
 const span=(r?:Row)=>r?.start?[dt(r.start,true),dt(r.finish,true)].join(' – '):'Нет дат'
 return <Modal label="Проверка изменений" close={close}><div className="review">
 <div className="row"><h2>Проверка изменений</h2><button className="icon" aria-label="Отменить" onClick={close}><X/></button></div>
 {data.error&&<div className="error" role="alert">{data.error}</div>}
 {summary&&<p>{summary}</p>}
 {data.transfer&&<div className="finish">{dt(data.transfer.before,true)}<ArrowRight size={16}/>{dt(data.transfer.after,true)}</div>}
 {data.transfer?.source==='yandex'&&state.tasks.find(t=>t.id===data.action.id)?.project_id&&
   <small>Изменится актуальный план проекта. Первоначальный план сохранится.</small>}
 {data.completed&&<b>Фактическое завершение · {dt(data.completed,true)}</b>}
 {data.started?.map((t:Row)=><div className="handover" key={t.id}>Перейдёт в работу · {t.title}<small>Фактический старт {dt(t.start,true)}</small></div>)}
 {data.impact&&<div className="handover">Фаз · {data.impact.stages}　Задач · {data.impact.tasks}　Связей · {data.impact.edges}
 {data.links?.slice(0,8).map((e:Row)=><small key={e.pred+e.succ}>{title(e.pred)} → {title(e.succ)}</small>)}</div>}
 {data.after?.rows && <div className="finish"><Flag size={16}/>Финиш по плану <b>{dt(data.before?.finish,true)}</b><ArrowRight size={16}/><b>{dt(data.after.finish,true)}</b>
 {data.forecast&&<span>Прогноз {dt(data.forecast.finish,true)}</span>}</div>}
 {data.after?.incomplete && <p className="notice">План неполный. Финиш рассчитан только по известным датам.</p>}
 {data.warnings?.map((m:string,i:number)=><p key={i} className="notice">{m}</p>)}
 {data.conflicts?.map((k:string)=><p key={k} className="notice"><AlertTriangle/> Проверьте факт или связанные работы · {title(k)}</p>)}
 {data.action?.kind==='batch'&&<div className="changes">{data.action.data.slice(offset,offset+40).map((r:Row)=><div key={r.id}><b>{title(r.id)}</b>{r.status} {r.dri&&nameOf(state,r.dri)} {r.archived&&'В архив'}</div>)}</div>}
 {changes.length>0&&<div className="changes">{changes.slice(offset,offset+40).map(k=><div key={k}>
 <b>{title(k)}</b><span>{span(data.before?.rows[k])}</span><ArrowRight size={16}/><span>{span(data.after?.rows?.[k])}</span>
 <small className="w-full">{data.differences[k].join(' · ')} {data.after?.rows?.[k]?.causes?.map(title).join(', ')}</small>
 </div>)}</div>}
 {Math.max(changes.length,data.action?.kind==='batch'?data.action.data.length:0)>40&&<div className="row">
 <button className="btn" disabled={!offset} onClick={()=>shift(offset-40)}>Назад</button>
 <span>С {offset+1} · всего {Math.max(changes.length,data.action?.kind==='batch'?data.action.data.length:0)}</span>
 <button className="btn" disabled={offset+40>=Math.max(changes.length,data.action?.kind==='batch'?data.action.data.length:0)} onClick={()=>shift(offset+40)}>Далее</button>
 </div>}
 {Object.entries(data.remaining||{}).map(([k,v])=><p key={k}>{title(k)} · новый остаток {String(v??'не указан')}</p>)}
 <div className="actions"><button className="btn" disabled={busy} onClick={close}>Отмена</button>
 <button className="primary" disabled={busy} onClick={confirm}><Check/>Подтвердить</button></div>
 </div></Modal>
}
