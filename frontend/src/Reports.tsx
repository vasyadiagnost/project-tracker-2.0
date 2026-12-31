import {useEffect, useState} from 'react'
import {Download, RefreshCw, FolderOpen, FolderCog, ChevronDown} from 'lucide-react'
import {call, type State, type Row, dateText} from './types'
import './reports.css'

type Pair = [string, number]
type Chart = {title:string, rows:Pair[]}
type Incident = {
 number:number, title:string, owner:string, action:string, due:string, reason:string, overdue:boolean
}
type Section<T> = {title:string, count:number, items:T[], empty:string}
type Card = {tag:string, kind:'Задача'|'Проект', index:number, reference:string, extra:[string,string][]}
type Report = {
 title:string, as_of:string, fingerprint:string, columns:string[], rows:string[][], kpi:{total:number},
 visual:{
  subtitle:string, metrics:Pair[], charts:Chart[], scale:string, upcoming:string,
  attention:Section<Incident>, schedule:Section<string[]> & {labels:string[],note:string[]},
  details:{groups:Record<Card['kind'],string[][]>,cards:Card[]}
 }
}

function Bars({chart,total}:{chart:Chart,total:number}){
 return <section className="report-bars">
  <h3>{chart.title}</h3>
  {chart.rows.map(([label,value])=><div key={label}>
   <span>{label}</span>
   <progress aria-label={label} aria-valuetext={value+' из '+total} max={total} value={value}/>
   <strong>{value}</strong>
  </div>)}
 </section>
}

function Heading({section}:{section:Section<unknown>}){
 return <div className="report-heading"><h3>{section.title}</h3>
  {section.count>0&&<span>Показано {section.items.length} из {section.count}</span>}
 </div>
}

function openDetail(number:number){
 const detail=document.getElementById('report-task-'+number)
 if(detail instanceof HTMLDetailsElement){
  detail.open=true
  detail.querySelector('summary')?.focus({preventScroll:true})
  detail.scrollIntoView({block:'start'})
 }
}

function Attention({section}:{section:Section<Incident>}){
 return <section className="report-incidents">
  <Heading section={section}/>
  {!section.count&&<p>{section.empty}</p>}
  {section.items.map(item=><button type="button" key={item.number} className="report-issue"
   data-late={item.overdue} onClick={()=>openDetail(item.number)}
   aria-label={'Перейти к задаче № '+item.number+' · '+item.title}>
   <span><strong>№ {item.number} · {item.title}</strong><b>{item.reason}</b></span>
   <span><span>{item.owner}</span><span>{item.due}</span><span>{item.action}</span></span>
  </button>)}
 </section>
}

function Deadlines({section}:{section:Report['visual']['schedule']}){
 return <section className="report-schedule">
  <Heading section={section}/>
  {!section.count?<p>{section.empty}</p>:<>
   <div className="report-dates" tabIndex={0} role="region" aria-label="Таблица сроков проектов">
    <table aria-label={section.title}><thead><tr>
     {section.labels.map(label=><th key={label} scope="col">{label}</th>)}
    </tr></thead><tbody>
     {section.items.map((row,i)=><tr key={i}>{row.map((value,j)=>
      <td key={j} className={j<5||!value?'':Number(value)>0?'report-late':'report-on-time'}>{value||'—'}</td>
     )}</tr>)}
    </tbody></table>
   </div>
   <p>{section.note.join(' ')}</p>
  </>}
 </section>
}

function ReportCard({data,card,initial}:{data:Report,card:Card,initial:boolean}){
 const [open,expand]=useState(initial)
 const {index,kind,reference}=card
 const row=data.rows[index]
 const value=(label:string)=>row[data.columns.indexOf(label)]
 const task=kind==='Задача'
 const fields=data.visual.details.groups[kind]
 return <details className="report-card" id={task?'report-task-'+(index+1):undefined} open={open}
  onToggle={event=>expand(event.currentTarget.open)}>
  <summary><b>{card.tag}</b><strong>{value(kind)}</strong>
   {!open&&task&&<span>{value('Статус')} · {value('Срок')||'Без срока'}</span>}<ChevronDown size={17}/>
  </summary>
  {open&&<div className="report-fields">{fields.map(group=>{
   const keys=group.filter(label=>value(label))
   if(!keys.length)return null
   return <dl key={group[0]} className="report-group">
    {keys.map(label=><div key={label} data-label={label}>
     <dt>{label}</dt><dd>{label==='Проект'&&reference?reference+' · ':''}{value(label)}</dd>
    </div>)}
   </dl>
  })}
  {card.extra.map(([name,text])=><dl key={name} className="report-group"><div>
   <dt>{name}</dt><dd>{text}</dd>
  </div></dl>)}</div>}
 </details>
}

function Summary({data}:{data:Report}){
 const v=data.visual
 const total=data.kpi.total
 return <article className="report-text" aria-label="Сводка отчёта">
  <div className="report-masthead">
   <strong><i aria-hidden="true"/>Project Tracker 2.0</strong>
   <time dateTime={data.as_of}>Срез на {dateText(data.as_of,true)}</time>
  </div>
  <h2>{data.title}</h2><p>{v.subtitle}</p>
  {!total?<div className="empty"><h3>Данных нет.</h3>
    <p>На дату среза выбранным фильтрам не соответствует ни одна задача.</p></div>:<>
   <dl className="report-kpis">
    {v.metrics.map(([label,n])=><div key={label}><dt>{label}</dt><dd data-zero={n===0}>{n}</dd></div>)}
   </dl>
   <div className="report-charts">{v.charts.map(chart=><Bars key={chart.title} chart={chart} total={total}/>)}</div>
   <p>{v.scale}</p>
   <div className="report-upcoming">{v.upcoming}</div>
   <Attention section={v.attention}/>
   <Deadlines section={v.schedule}/>
   <section className="report-appendix">
    <h3>Детализация задач</h3>
    {v.details.cards.map((card,i)=><ReportCard key={card.tag} data={data} card={card}
      initial={v.details.cards.length<=30||i<2}/>)}
   </section>
  </>}
 </article>
}

const formats: Record<string, string> = {
 txt:'Текстовая сводка', xlsx:'Книга Excel', pdf:'Версия для печати',
 csv:'Таблица UTF-8 для Excel. Разделитель — точка с запятой. Перед возможными формулами добавляется апостроф.',
 json:'Сводка, показатели и исходные строки таблицы в UTF-8',
}

export function Reports({state:s}:{state:State}){
 const [folder,choose]=useState(''),[extra,toggle]=useState(false)
 const [filters,set]=useState<Row>({}),[data,show]=useState<Report>(),[file,output]=useState(''),[error,fail]=useState('')
 const [table,mode]=useState(false),[revision,refresh]=useState(0),[busy,saving]=useState(false)
 const attr=(key:string)=>({value:filters[key]||'',onChange:(e:{target:{value:string}})=>set({...filters,[key]:e.target.value})})
 useEffect(()=>{call({op:'report_folder'}).then(d=>choose(d.folder)).catch(e=>fail(e.message))},[])
 async function directory(open=false){
  if(busy)return
  saving(true);fail('')
  try{
   const d=await call({op:open?'open_report_folder':'choose_report_folder'})
   if(d.changed){choose(d.folder);output('')}
  }catch(e){fail((e as Error).message)}finally{saving(false)}
 }
 useEffect(()=>{
  let current=true
  fail('');output('');show(undefined)
  call<Report>({op:'report',filters}).then(result=>{if(current)show(result)}).catch(e=>{if(current)fail(e.message)})
  return ()=>{current=false}
 },[s,filters,revision])
 async function save(format:string){
  if(!data||busy)return
  saving(true);output('');fail('')
  try{
   const result=await call({op:'export',format,filters,fingerprint:data.fingerprint})
   output(result.path)
  }catch(e){fail((e as Error).message)}finally{saving(false)}
 }
 return <section className="panel report">
 <div className="filters">
 <select aria-label="Проект отчёта" {...attr('project_id')}><option value="">Все проекты и задачи</option>
 <option value="standalone">Отдельные задачи</option>{s.projects.map(p=><option key={p.id} value={p.id}>{p.title}</option>)}</select>
 <select aria-label="Статус отчёта" {...attr('status')}><option value="">Все статусы</option>{s.statuses.map(v=><option key={v}>{v}</option>)}</select>
 <select aria-label="Ответственный в отчёте" {...attr('dri')}><option value="">Все ответственные</option><option value="unassigned">Не назначен</option>
 {s.contacts.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select>
 <select aria-label="Срез отчёта" {...attr('risk')}><option value="">Все категории</option>
 {Object.entries({red:'Красная зона',active:'Активные',today:'Сегодня',soon:'Приближаются',overdue:'Просроченные',risk:'С риском',blocked:'Блокировки',waiting:'Ждём ответ',review:'На проверке',stuck:'Зависшие',milestone:'Вехи'}).map(([id,v])=><option key={id} value={id}>{v}</option>)}</select>
 <label><input type="checkbox" checked={!!filters.archive} onChange={e=>set({...filters,archive:e.target.checked})}/>С архивом</label>
 <button className="icon" aria-label="Обновить отчёт" onClick={()=>refresh(revision+1)}><RefreshCw/></button>
 </div>
 {error&&<div role="alert" className="error">{error}</div>}
 {data&&<>
 <div className="panel-head report-toolbar">
 <div className="views"><button className={!table?'selected':''} aria-pressed={!table} onClick={()=>mode(false)}>Сводка</button>
 <button className={table?'selected':''} aria-pressed={table} onClick={()=>mode(true)}>Таблица</button></div>
 <div className="actions">{['pdf','xlsx',...(extra?['txt','csv','json']:[])].map(format=><button className={format==='pdf'?'primary':'btn'} title={formats[format]}
 disabled={busy} key={format} onClick={()=>save(format)}><Download/>{format.toUpperCase()}</button>)}
 <button className="link" aria-expanded={extra} onClick={()=>toggle(!extra)}>{extra?'Скрыть':'Ещё'}<ChevronDown size={16}/></button></div></div>
 <div className="export-path">
 <div className="grow"><small>Папка для сохранения до закрытия приложения</small><span>{folder}</span></div>
 <button className="btn" disabled={busy} onClick={()=>directory()}><FolderCog/>Выбрать папку</button>
 <button className="link" disabled={busy} onClick={()=>directory(true)}><FolderOpen size={16}/>Открыть папку с отчётом</button>
 </div>
 {file&&<output role="status">Сохранено в {file}</output>}
 {table?<><div className="panel-head"><h2>{data.title}</h2><small>Срез на {dateText(data.as_of,true)} · задач {data.kpi.total}</small></div>
 <div className="report-table"><table><thead><tr>{data.columns.map((v,i)=><th key={i}>{v}</th>)}</tr></thead>
 <tbody>{data.rows.map((r,i)=><tr key={i}>{r.map((v,j)=><td key={j}>{v}</td>)}</tr>)}</tbody></table></div></>:
 <Summary data={data} key={data.fingerprint}/>}
 </>}</section>
}
