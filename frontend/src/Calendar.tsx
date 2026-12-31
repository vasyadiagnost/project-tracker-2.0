import {useMemo, useState} from 'react'
import {Bell, CalendarClock, CalendarDays, ChevronLeft, ChevronRight, Diamond, Flag, List, ListChecks, X} from 'lucide-react'
import {dateText, type Open, type Preview, type State} from './types'
import {CalendarSource, type Meeting} from './GoogleCalendar'
import './calendar.css'

const kinds = {
  due:{icon:ListChecks,label:'Срок',caption:'Сроки'},
  control:{icon:Flag,label:'Контрольная дата',caption:'Контроль'},
  milestone:{icon:Diamond,label:'Веха',caption:'Вехи'},
  reminder:{icon:Bell,label:'Напоминание',caption:'Напоминания'},
  meeting:{icon:CalendarClock,label:'Встреча',caption:'Встречи Google'},
  yandex:{icon:CalendarClock,label:'Встреча',caption:'Встречи Яндекса'},
}
type Kind = keyof typeof kinds
type Entry = State['calendar'][number] | (Meeting & {provider:'google'|'yandex'})
type Remote = {month:string,entries:Meeting[]}
const all = Object.keys(kinds) as Kind[]
const weekdays = ['Пн','Вт','Ср','Чт','Пт','Сб','Вс']
const monthFormat = new Intl.DateTimeFormat('ru',{month:'long',year:'numeric',timeZone:'UTC'})
const dateFormat = new Intl.DateTimeFormat('ru',{weekday:'long',day:'numeric',month:'long',timeZone:'UTC'})
const stamp = (value:string)=>new Date(value+'T00:00:00Z')

// Only the viewport is calculated here. All event dates and eligibility come from Python.
function monthDays(month:string){
  const first = stamp(month+'-01')
  const end = new Date(first)
  end.setUTCMonth(end.getUTCMonth()+1,0)
  const pad = (first.getUTCDay()+6)%7
  const size = Math.ceil((pad+end.getUTCDate())/7)*7
  return Array.from({length:size},(_,i)=>{
    const date = new Date(first)
    date.setUTCDate(1+i-pad)
    return date.getUTCFullYear()<1 || date.getUTCFullYear()>9999?'':date.toISOString().slice(0,10)
  })
}

export function Calendar({state,open,preview,configureGoogle,configureYandex}:{
  state:State,open:Open,preview:Preview,configureGoogle:()=>void,configureYandex:()=>void
}){
  const [offsetMonth,setMonth] = useState<string|null>(null)
  const [google,setGoogle] = useState<Remote>({month:'',entries:[]})
  const [yandex,setYandex] = useState<Remote>({month:'',entries:[]})
  const [list,setList] = useState(false)
  const [focus,setFocus] = useState('')
  const [scope,setScope] = useState('')
  const [off,toggle] = useState(new Set<Kind>())
  const month = offsetMonth??state.today.slice(0,7)
  const days = useMemo(()=>monthDays(month),[month])
  const tasks = useMemo(()=>new Map(state.tasks.map(t=>[t.id,t])),[state.tasks])
  const projects = useMemo(()=>new Map(state.projects.map(p=>[p.id,p.title])),[state.projects])
  const contacts = useMemo(()=>new Map(state.contacts.map(c=>[c.id,c.name])),[state.contacts])
  const {byDate,counts} = useMemo(()=>{
    const byDate = new Map<string,Entry[]>()
    const counts = {due:0,control:0,milestone:0,reminder:0,meeting:0,yandex:0}
    const visible = new Set(days)
    for(const entry of state.calendar){
      if(!visible.has(entry.date))continue
      const task = tasks.get(entry.task_id)
      if(!task || scope && (scope==='standalone'?task.project_id:task.project_id!==scope))continue
      if(entry.date.startsWith(month)) counts[entry.kind]++
      if(off.has(entry.kind))continue
      if(!byDate.has(entry.date)) byDate.set(entry.date,[])
      byDate.get(entry.date)!.push(entry)
    }
    for(const [provider,remote,filter] of [['google',google,'meeting'],['yandex',yandex,'yandex']] as const){
      if(remote.month!==month)continue
      counts[filter]=remote.entries.length
      if(!off.has(filter)) for(const item of remote.entries){
        if(!byDate.has(item.date))byDate.set(item.date,[])
        byDate.get(item.date)!.push({...item,provider})
      }
    }
    for(const entries of byDate.values()){
      entries.sort((a,b)=>(a.time??'').localeCompare(b.time??'')||all.indexOf(a.kind)-all.indexOf(b.kind))
    }
    return {byDate,counts}
  },[days,month,tasks,scope,off,state.calendar,google,yandex])
  const agenda = days.filter(d=>d.startsWith(month)&&byDate.has(d)&&(!focus||d===focus))
  function navigate(delta:number){
    const date = stamp(month+'-01')
    date.setUTCMonth(date.getUTCMonth()+delta)
    setMonth(date.toISOString().slice(0,7))
    setFocus('')
  }
  function showDay(date:string){
    setMonth(date.slice(0,7))
    setFocus(date)
    setList(true)
  }
  function flip(kind:Kind){
    const next = new Set(off)
    if(!next.delete(kind)) next.add(kind)
    toggle(next)
  }
  function event(entry:Entry,i:number){
    if(entry.kind==='meeting'){
      const time = entry.all_day?'Весь день':[entry.time,entry.until].filter(Boolean).join('–')
      const source = entry.provider==='google'?'Google Календарь':'Яндекс Календарь'
      const label = [source,dateText(entry.date,true),time,entry.title].join(' · ')
      return <div key={i} className="cal-event" data-kind="meeting" data-provider={entry.provider}
        data-date={entry.date} role="group" aria-label={label} title={label}>
        <span className="cal-provider-tag" aria-hidden>{entry.provider==='google'?'G':'Я'}</span>
        {list && <span className="cal-kind">Встреча</span>}
        {(list||!entry.all_day) && <time>{list?time:entry.time}</time>}
        <span className="cal-caption"><b>{entry.title}</b>{list&&<small>{source}</small>}</span>
      </div>
    }
    const task = tasks.get(entry.task_id)!
    const {icon:Icon,label} = kinds[entry.kind]
    const source = projects.get(task.project_id)||'Отдельная задача'
    const owner = contacts.get(task.dri)||'Не назначен'
    const stamp = [label,dateText(entry.date,true),entry.time].filter(Boolean).join(' · ')
    const title = [stamp,task.title,source,owner,task.status].join('\n')
    return <button key={i} className="cal-event" data-kind={entry.kind} data-task-id={entry.task_id}
      data-date={entry.date} title={title} aria-label={title} onClick={()=>open('tasks',task)}>
      <Icon size={15} aria-hidden/>
      {list && <span className="cal-kind">{label}</span>}
      {entry.time && <time>{entry.time}</time>}
      <span className="cal-caption"><b>{task.title}</b>{list && <small>{source} · {owner}</small>}</span>
      {list && <><span className="cal-status">{task.status}</span><ChevronRight size={16}/></>}
    </button>
  }
  return <section className="calendar panel" aria-label="Календарь задач">
    <div className="cal-sources">
      <CalendarSource service="yandex" month={month} zone={state.settings.zone||''} version={state.version}
        preview={preview} show={setYandex} configure={configureYandex}/>
      <CalendarSource service="google" month={month} zone={state.settings.zone||''} version={state.version}
        preview={preview} show={setGoogle} configure={configureGoogle}/>
    </div>
    <div className="cal-header">
      <div className="cal-month">
        <button className="icon" aria-label="Предыдущий месяц" disabled={month==='0001-01'} onClick={()=>navigate(-1)}><ChevronLeft/></button>
        <h2 aria-live="polite">{monthFormat.format(stamp(month+'-01'))}</h2>
        <button className="icon" aria-label="Следующий месяц" disabled={month==='9999-12'} onClick={()=>navigate(1)}><ChevronRight/></button>
      </div>
      <button className="btn" onClick={()=>{setMonth(null);setFocus('')}}>Сегодня</button>
      <select aria-label="Фильтр по проекту" value={scope} onChange={e=>setScope(e.target.value)}>
        <option value="">Все задачи</option>
        <option value="standalone">Без проекта</option>
        {state.projects.map(p=><option key={p.id} value={p.id}>{p.title}</option>)}
      </select>
      <div className="cal-mode" role="group" aria-label="Представление календаря">
        <button aria-pressed={!list} onClick={()=>{setList(false);setFocus('')}}><CalendarDays size={15}/>Месяц</button>
        <button aria-pressed={list} onClick={()=>{setList(true);setFocus('')}}><List size={15}/>Список</button>
      </div>
    </div>
    <div className="cal-filters" role="group" aria-label="Типы событий">
      {all.filter(kind=>(kind!=='meeting'&&kind!=='yandex')||counts[kind]>0).map(kind=>{
        const {icon:Icon,caption} = kinds[kind]
        return <button key={kind} aria-pressed={!off.has(kind)} data-kind={kind} onClick={()=>flip(kind)}>
          <Icon size={15}/>{caption}<b>{counts[kind]}</b>
        </button>
      })}
      {focus && <button aria-label="Показать весь месяц" onClick={()=>setFocus('')}>
        {dateText(focus,true)}<X size={14}/>
      </button>}
    </div>
    {list?<div className="cal-agenda">
      {agenda.map(date=><section key={date}>
        <h3>{dateFormat.format(stamp(date))}{date===state.today && <span>Сегодня</span>}</h3>
        {byDate.get(date)!.map(event)}
      </section>)}
      {!agenda.length && <div className="empty">
        <CalendarDays size={24}/><h3>Событий нет</h3><p>Выберите другую дату или измените фильтры.</p>
        {focus && <button className="btn" onClick={()=>setFocus('')}>Показать весь месяц</button>}
      </div>}
    </div>:<div className="cal-scroll">
      <div className="cal-grid">
        {weekdays.map(d=><div key={d} className="cal-weekday">{d}</div>)}
        {days.map((date,i)=>{
          if(!date)return <div key={i}/>
          const events = byDate.get(date)??[]
          return <div key={date} data-date={date} className={'cal-day'+(date.startsWith(month)?'':' cal-other')}>
            <button type="button" className="cal-number" onClick={()=>showDay(date)}
              aria-current={date===state.today?'date':undefined} aria-label={dateFormat.format(stamp(date))}>
              {Number(date.slice(8))}
            </button>
            {events.slice(0,3).map(event)}
            {events.length>3 && <button className="cal-more" onClick={()=>showDay(date)}>Ещё {events.length-3}</button>}
          </div>
        })}
      </div>
    </div>}
  </section>
}
