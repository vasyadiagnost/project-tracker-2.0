import {ListChecks,CalendarDays,AlertCircle,Clock3,ArrowUpRight,ArrowRight,Plus,FolderPlus} from 'lucide-react'
import {dateText as dt,type State,type Open,type Row} from './types'
import {Empty,TaskList} from './ui'

export function Home({state,open,project,select}:{state:State,open:Open,project:(id:string)=>void, select:(v:string)=>void}){
 const active=state.tasks.filter(t=>t.active)
 const projects=state.projects.filter(t=>!t.archived)
 const group=(k:string)=>k==='active'?active:active.filter(t=>t[k])
 const alert=active.filter(t=>t.risk||t.red||t.waiting||t.review)
 const metrics=[['active','В работе и в плане',ListChecks],['today','Срок сегодня',CalendarDays],['overdue','Просрочено',AlertCircle],['blocked','Заблокировано',Clock3]] as const
 return <>
 <div className="metrics">{metrics.map(([id,label,Icon])=><button key={id} className={'metric '+id} onClick={()=>select(id)}>
 <span className="metric-icon"><Icon size={21}/></span><span><small>{label}</small><strong>{group(id).length}</strong></span><ArrowUpRight className="metric-go" size={16}/></button>)}</div>
 {!projects.length&&!active.length?<section className="welcome">
 <div><small>ПЕРВЫЕ ШАГИ</small><h2>С чего начнём?</h2><p>Соберите план проекта по фазам или запишите отдельную задачу со сроком. Все данные хранятся на этом компьютере.</p>
 <div className="actions"><button className="primary" onClick={()=>open('projects')}><FolderPlus/>Создать проект</button><button className="btn" onClick={()=>open('tasks')}><Plus/>Добавить задачу</button></div></div>
 <svg viewBox="0 0 320 202" aria-hidden="true"><g transform="rotate(-5 160 95)">
 <rect x="28" y="32" width="251" height="150" rx="14" fill="#a1d8ce"/>
 <rect x="36" y="24" width="251" height="150" rx="14" fill="white" stroke="#bfdbd8"/>
 <path d="M36 58H287M92 59V173M151 59V173M210 59V173" fill="none" stroke="#dfebef"/>
 <path d="M57 42H123" stroke="#203644" strokeWidth="7" strokeLinecap="round"/>
 <path d="M57 80H144V111H211V143" stroke="#729099" strokeWidth="2" fill="none"/>
 <path d="M57 80H129M206 143H263" stroke="#119989" strokeWidth="15" strokeLinecap="round"/>
 <path d="M145 111H209" stroke="#efae50" strokeWidth="15" strokeLinecap="round"/>
 </g><circle cx="269" cy="42" r="26" fill="#1b3949"/><path d="M258 42L266 50L281 34" stroke="white" strokeWidth="4" strokeLinecap="round" fill="none"/></svg>
 </section>:null}
 {!!active.length&&<div className="phases">{Object.entries({red:'Красная зона',soon:'Скоро',stuck:'Зависшие',waiting:'Ждём ответ',review:'На проверке'}).map(([k,v])=>
 <button key={k} className="btn" onClick={()=>select(k)}>{v} · {group(k).length}</button>)}<button className="btn" onClick={()=>select('single')}>Отдельные · {active.filter(t=>!t.project_id).length}</button></div>}
 <div className="columns">
 <section className="panel"><div className="panel-head"><h2>Требуют внимания</h2><button className="link" onClick={()=>select('active')}>Все задачи <ArrowRight size={15}/></button></div>
 {alert.length?<TaskList tasks={alert.slice(0,10)} state={state} open={open}/>:<Empty title="Нет срочных дел" description="Здесь появятся задачи с риском срыва, ожиданием ответа и близкими сроками."/>}</section>
 <section className="panel"><div className="panel-head"><h2>Ход проектов</h2><button className="icon" aria-label="Создать ещё один проект" onClick={()=>open('projects')}><Plus/></button></div>
 {projects.length?projects.map(p=><ProjectLine key={p.id} p={p} go={()=>project(p.id)}/>):<Empty title="Проектов пока нет"/>}</section>
 </div></>
}
export function ProjectLine({p,go}:{p:Row,go:()=>void}){
 return <button className="project-line" onClick={go}><div className="row"><b>{p.title}</b><span>{p.progress}%</span></div>
 <progress max="100" value={p.progress}/>
 <small>Цель {dt(p.target_date,true)} · Первоначальный {dt(p.baseline_finish,true)}</small>
 <div className="row"><small>{p.done_count} из {p.task_count} задач</small><small className={p.delta>0?'danger':''}>{p.incomplete?'Неполный план':'Прогноз '+dt(p.forecast_finish,true)}{p.delta>0?' (+'+p.delta+' дн.)':''}</small></div>
 </button>
}
