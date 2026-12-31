import {useId, useLayoutEffect, useMemo, useRef, useState, type PointerEvent} from 'react'
import {CalendarDays, ChevronDown, ChevronRight, Diamond, Folder, FolderOpen, Layers3, TriangleAlert} from 'lucide-react'
import {dateText, type Open, type Preview, type Row, type State} from './types'
import './gantt.css'

type Props = {
  state:State, pid:string, preview:Preview, open:Open, recovery:boolean,
  editDraft:(key:string)=>void, baseline:Row|null
}
type Item = {type:'project'|'stage'|'task',key:string,record:Row,span:Row,depth:number}
type View = {left:number,top:number,width:number,height:number}
type Drag = {id:string,startX:number,scroll:number,source:number,resize:boolean,pointer:number}
const ROW=56, HEADER=56
const scales = [{name:'Дни',px:36},{name:'Недели',px:12},{name:'Месяцы',px:4}]
// Coordinates only. The Python preview applies work days, anchors, FS and lag.
const day = (s:string)=>Date.parse(s+'T00:00:00Z')/86400000
const iso = (n:number)=>new Date(n*86400000).toISOString().slice(0,10)
const monthFmt = new Intl.DateTimeFormat('ru',{month:'long',year:'numeric',timeZone:'UTC'})
const weekdays = ['вс','пн','вт','ср','чт','пт','сб']
const reasons:Record<string,string> = {
  remaining_unknown:'Остаток не оценён',remaining_estimate:'Учтена оценка остатка',
  as_of_advanced:'Пересчёт на сегодня',predecessor_forecast:'Срок зависит от предшественников',
  actual_completion:'Завершено по факту',unknown_actual_finish:'Дата завершения неизвестна',
  actual_conflict:'Конфликт с фактом',blocked:'Старт заблокирован',unresolved:'Есть неопределённость',
  calendar_missing:'Не задан календарь',unscheduled:'Срок не рассчитан',
  archived:'В архиве',cancelled:'Отменена'
}

function range(row?:Row){
  if(!row?.start && !row?.finish) return 'Нет дат'
  if(row.start===row.finish) return dateText(row.start,true)
  return dateText(row.start,true)+' – '+dateText(row.finish,true)
}

function groupRows(state:State, pid:string, plan:Row, recovery:boolean, collapsed:Set<string>){
  const project = state.projects.find(p=>p.id===pid)!
  const result:Item[] = [{key:'project',type:'project',record:project,depth:0,span:recovery?{}:project}]
  if(collapsed.has('project')) return result
  const stages = state.stages.filter(s=>s.project_id===pid).sort((a,b)=>(a.sort_order??0)-(b.sort_order??0))
  const groups = new Map<string,Row[]>(stages.map(s=>[s.id,[]]))
  const other:Row[] = []
  for(const t of state.tasks){
    if(t.project_id===pid) (groups.get(t.stage_id)??other).push(t)
  }
  function addTasks(tasks:Row[],depth:number){
    for(const t of tasks) result.push({key:'task/'+t.id,type:'task',record:t,depth,span:plan.rows[t.id]??{}})
  }
  for(const s of stages){
    const key='stage/'+s.id
    result.push({key,type:'stage',record:s,depth:1,span:recovery?{}:s})
    if(!collapsed.has(key)) addTasks(groups.get(s.id)!,2)
  }
  if(stages.length && other.length){
    result.push({key:'unassigned',type:'stage',record:{title:'Без фазы'},depth:1,span:{}})
    if(!collapsed.has('unassigned')) addTasks(other,2)
  }else addTasks(other,1)
  return result
}

function timeline(plan:Row, current:Row, forecast:Row, baseline:Row|null, tasks:Row[], today:string, target?:string){
  let first = day(today), last = first, firstPlan = Infinity
  const extend = (s?:string)=>{if(s){const n=day(s); first=Math.min(n,first); last=Math.max(n,last)}}
  extend(target)
  for(const task of tasks){
    for(const source of [plan,current,forecast,baseline]){
      const row = source?.rows?.[task.id]
      extend(row?.start); extend(row?.finish)
    }
    extend(task.actual_start); extend(task.actual_finish)
    const start = plan.rows[task.id]?.start
    if(start) firstPlan=Math.min(firstPlan,day(start))
  }
  // Keep the Monday grid stable as the project grows. Pad both ends for dragging.
  const origin=first-(new Date(first*86400000).getUTCDay()+6)%7-14
  return {origin,count:last-origin+35,initial:isFinite(firstPlan)?firstPlan:day(today)}
}

function ticks(origin:number,px:number,scale:number,left:number,width:number){
  const first = origin + Math.floor(left/px)-1
  const last = first + Math.ceil(width/px)+3
  const labels = []
  const firstDay = new Date(first*86400000)
  firstDay.setUTCDate(1)
  for(let d=firstDay; d.getTime()/86400000<=last; d.setUTCMonth(d.getUTCMonth()+1)){
    const start = d.getTime()/86400000
    const next = new Date(d)
    next.setUTCMonth(next.getUTCMonth()+1)
    const end = next.getTime()/86400000
    const x = Math.max(left,(start-origin)*px)
    labels.push(<div key={'month'+start} className="gt-month" style={{left:x,width:(end-origin)*px-x}}>
      {monthFmt.format(d)}
    </div>)
  }
  const pieces = []
  for(let d=first;d<=last;d++){
    const stamp = new Date(d*86400000)
    const dow = stamp.getUTCDay(), n=stamp.getUTCDate()
    if(scale===1 && dow!==1 || scale===2 && n!==1 && n!==16) continue
    const x=(d-origin)*px
    const text=scale===0?String(n):scale===1?dateText(iso(d)):n===1?'1–15':'16+'
    labels.push(<div key={d} className="gt-unit" style={{left:x,width:scale===1?7*px:scale===2?15*px:px}}>
      {scale===0 && <small>{weekdays[dow]}</small>}{text}
    </div>)
    pieces.push(<i key={d} style={{left:x}}/>)
  }
  return {labels,pieces}
}

function arrow(x:number,y:number,u:number,v:number){
  if(u-x>=22) return `M${x},${y} H${x+11} V${v} H${u}`
  const bend=y+(v>y?1:-1)*26
  return `M${x},${y} H${x+9} V${bend} H${u-10} V${v} H${u}`
}

export function Gantt({state,pid,preview,open,recovery,editDraft,baseline}:Props){
  const plans = state.plans[pid]
  const current = plans.current, plan = recovery?plans.recovery:current
  const forecast = recovery?plans.recovery_forecast:plans.forecast
  const project = state.projects.find(p=>p.id===pid)!
  const today = project.today||state.today
  const [collapsed,fold] = useState(new Set<string>())
  const [highlight,setHighlight] = useState(false)
  const showPath = !recovery && highlight && !plans.cpm.reason
  const [scale,zoom] = useState(0)
  const [hidden,hide] = useState(new Set<string>())
  const [view,setView] = useState<View>({left:0,top:0,width:900,height:460})
  const [ghost,move] = useState<{id:string,delta:number,label:string,resize:boolean}|null>(null)
  const drag = useRef<Drag|null>(null), skipClick = useRef(false)
  const viewport = useRef<HTMLDivElement>(null)
  const marker = 'arrow'+useId().replace(/[^a-zA-Z0-9]/g,'')
  const panel = view.width<660?194:268
  const tasks = useMemo(()=>state.tasks.filter(t=>t.project_id===pid),[state.tasks,pid])
  const titles = useMemo(()=>new Map(tasks.map(t=>[t.id,t.title])),[tasks])
  const rows = useMemo(()=>groupRows(state,pid,plan??current,recovery,collapsed),[state,pid,plan,current,recovery,collapsed])
  const positions = useMemo(()=>new Map(rows.map((item,i)=>[item.key,i])),[rows])
  const {origin,count,initial} = useMemo(()=>timeline(plan??current,current,forecast,baseline,tasks,today,project.target_date),
    [plan,current,forecast,baseline,tasks,today,project.target_date])
  const mode = Math.max(scale,count*36>24000000?count*12>24000000?2:1:0)
  const px = scales[mode].px
  const width = Math.max(view.width-panel,px*count)
  const x = (s:string)=>(day(s)-origin)*px
  const first = Math.max(0,Math.floor(view.top/ROW)-4)
  const last = Math.min(rows.length,Math.ceil((view.top+view.height)/ROW)+4)
  const axis = useMemo(()=>ticks(origin,px,mode,view.left,view.width-panel),[origin,px,mode,view.left,view.width,panel])
  const previous = useRef<{pid:string,origin:number,px:number}|null>(null)

  function sync(){
    const el = viewport.current
    if(el) setView({left:el.scrollLeft,top:el.scrollTop,width:el.clientWidth,height:el.clientHeight})
  }
  useLayoutEffect(()=>{
    const el = viewport.current
    if(!el)return
    const resize = new ResizeObserver(sync)
    resize.observe(el)
    return ()=>resize.disconnect()
  },[Boolean(plan),tasks.length])
  useLayoutEffect(()=>{
    const el = viewport.current
    if(!el)return
    const old = previous.current
    const focus = old && old.pid===pid?old.origin+(el.scrollLeft+80)/old.px:initial
    if(old?.pid!==pid) el.scrollTop=0
    el.scrollLeft=Math.round((focus-origin)*px)-80
    previous.current={pid,origin,px}
    sync()
  },[pid,origin,px,Boolean(plan),Boolean(tasks.length)])

  function jump(d:number){
    if(viewport.current) viewport.current.scrollLeft=(d-origin)*px-80
  }
  function toggle(flags:Set<string>,key:string){
    const next=new Set(flags)
    if(!next.delete(key)) next.add(key)
    return next
  }
  function openTask(t:Row){ if(recovery)editDraft(t.id); else open('tasks',t) }
  function begin(e:PointerEvent<HTMLButtonElement>,id:string,span:Row){
    if(e.button!==0 || !e.isPrimary || drag.current)return
    const resize = (e.target as HTMLElement).classList.contains('gantt-resize')
    skipClick.current=false
    e.currentTarget.setPointerCapture(e.pointerId)
    drag.current={id,startX:e.clientX,scroll:view.left,source:day(resize?span.finish:span.start),resize,pointer:e.pointerId}
  }
  function distance(e:PointerEvent<HTMLButtonElement>,d:Drag){
    return Math.round((e.clientX-d.startX+(viewport.current?.scrollLeft??0)-d.scroll)/px)
  }
  function moving(e:PointerEvent<HTMLButtonElement>){
    const d=drag.current
    if(!d||d.pointer!==e.pointerId)return
    const delta=distance(e,d)
    if(delta)skipClick.current=true
    move(delta?{id:d.id,delta:delta*px,label:dateText(iso(d.source+delta),true),resize:d.resize}:null)
  }
  function cancel(){
    drag.current=null
    move(null)
  }
  async function end(e:PointerEvent<HTMLButtonElement>){
    const d=drag.current
    if(!d||d.pointer!==e.pointerId)return
    const delta=distance(e,d)
    cancel()
    if(!delta)return
    skipClick.current=true
    await preview({kind:recovery?'recovery':'plan',project_id:pid,
      edits:[{id:d.id,[d.resize?'finish':'anchor']:iso(d.source+delta)}]})
  }

  if(!plan) return <p className="notice">Создайте антикризисный план для редактирования.</p>
  if(!tasks.length)return <section className="panel gantt"><div className="empty">
    <h3>График пока пуст</h3><p>Добавьте первую работу или веху в проект.</p>
  </div></section>

  const layers = [
    ['base','Первоначальный'],[recovery?'draft':'current',recovery?'Антикризисный':'Актуальный'],
    ...(recovery?[['current','Актуальный']]:[]),['forecast','Прогноз'],['actual','Факт']
  ]
  function stripe(key:string,label:string,span?:Row){
    if(hidden.has(key) || !span || (!span.start && !span.finish))return null
    const left=x(span.start||span.finish)
    const length=span.start&&span.finish?Math.max(4,x(span.finish)-left+px):6
    return <span className={'gt-stripe gantt-'+key} data-start={span.start} data-finish={span.finish}
      title={label+' · '+range(span)} style={{left,width:length}}/>
  }
  function render(item:Item,i:number){
    const {record:t,span,key,type,depth}=item
    const task=type==='task', expanded=!collapsed.has(key), scheduled=span.start&&span.finish
    const milestone=task && plan.tasks[t.id]?.kind==='milestone'
    const fc=task?forecast?.rows?.[t.id]:null
    const actual={start:t.actual_start,finish:t.actual_finish}
    const title = [t.title, (recovery?'Антикризисный':'Актуальный')+' · '+range(span)]
    if(task){
      if(baseline?.rows[t.id])title.push('Первоначальный · '+range(baseline.rows[t.id]))
      if(fc)title.push('Прогноз · '+range(fc))
      if(t.actual_start||t.actual_finish)title.push('Факт · '+range(actual))
      title.push(...(t.signals||[]),...(fc?.reasons||[]).map((code:string)=>reasons[code]).filter(Boolean))
      if(fc?.causes?.length)title.push('Влияют · '+fc.causes.map((k:string)=>titles.get(k)||k).join(', '))
    }
    const hint=[...new Set(title)].join('\n')
    const icon = task?(milestone?<Diamond size={14}/>:null):type==='project'?<Layers3 size={15}/>:
      expanded?<FolderOpen size={15}/>:<Folder size={15}/>
    const left=scheduled?x(span.start):0, length=scheduled?x(span.finish)-left+px:0
    const reserve = task && showPath && plans.cpm.rows[t.id]
    const metric = reserve ? (reserve.critical?'Критический путь':'Резерв '+reserve.float+' раб. дн.') : task ? range(span) : t.task_count!==undefined?`${t.task_count} задач · ${t.progress}%`:''
    const dragging = ghost?.id===t.id?ghost:null
    const edit = recovery?'draft':'current'
    return <div key={key} className={'gantt-row gt-'+type} data-task-id={task?t.id:undefined}
      style={{top:HEADER+i*ROW,height:ROW}}>
      <button type="button" className="gantt-node" title={hint} style={{width:panel,paddingLeft:12+depth*14}}
        aria-expanded={task?undefined:expanded}
        onClick={()=>task?openTask(t):fold(toggle(collapsed,key))}>
        {!task && (expanded?<ChevronDown size={14}/>:<ChevronRight size={14}/>)}
        {icon}
        <span><b>{t.title}</b><small>{t.archived?'В архиве · ':''}{metric}</small></span>
        {task&&t.risk && <TriangleAlert className={t.overdue?'gt-late':'gt-risk'} size={15} aria-label="Риск"/>}
      </button>
      <div className="gt-track" style={{left:panel}}>
        {!task && scheduled && <i className="gt-summary" style={{left,width:length}}/>}
        {task && <>
          {stripe('base','Первоначальный',baseline?.rows[t.id])}
          {recovery && stripe('current','Актуальный',current.rows[t.id])}
          {fc?.finish && stripe('forecast','Прогноз',fc)}
          {stripe('actual','Факт',actual)}
          {!scheduled && <button className="gt-missing" style={{left:view.left+18}} onClick={()=>openTask(t)}>
            Указать сроки
          </button>}
          {scheduled && <button type="button" className={'gantt-bar gantt-'+edit+(reserve?.critical?' gt-critical':'')+(milestone?' gantt-mile':'')}
            aria-label={'Изменить даты · '+t.title} title={hint} data-start={span.start} data-finish={span.finish}
            style={{left:milestone?left+px/2-9:left+1,width:milestone?18:Math.max(6,length-2)}}
            onPointerDown={e=>begin(e,t.id,span)} onPointerMove={moving} onPointerUp={end}
            onLostPointerCapture={cancel} onPointerCancel={cancel}
            onKeyDown={e=>{if(e.key==='Escape'){skipClick.current=true;cancel()}}}
            onClick={e=>{if(!e.detail||!skipClick.current)openTask(t);skipClick.current=false}}>
            {!milestone && length>92 && <span>{t.title}</span>}
            {!milestone && <i className="gantt-resize" title="Изменить дату окончания"/>}
          </button>}
          {dragging && <span className="gt-ghost" style={{left:left+(dragging.resize?0:dragging.delta),
            width:Math.max(8,length+(dragging.resize?dragging.delta:0))}}><b>{dragging.label}</b></span>}
        </>}
      </div>
    </div>
  }
  const clipWidth=Math.max(1,view.width-panel), clipHeight=Math.max(1,(last-first)*ROW)
  return <section className="panel gantt" aria-label="Диаграмма Ганта" data-day-width={px}>
    <div className="gt-toolbar">
      <div className="gt-scale" role="group" aria-label="Масштаб">
        {scales.map((s,i)=><button type="button" key={s.name} aria-pressed={mode===i}
          disabled={count*s.px>24000000} onClick={()=>zoom(i)}>{s.name}</button>)}
      </div>
      {!recovery && <button className="btn" aria-pressed={highlight} onClick={()=>setHighlight(!highlight)}>Критический путь</button>}
      <button className="btn" onClick={()=>jump(initial)}>Начало плана</button>
      <button className="btn" onClick={()=>jump(day(today))}><CalendarDays/>Сегодня</button>
    </div>
    {highlight && !recovery && <div className="gt-help" role="status">
      {plans.cpm.reason ?? <><span>Актуальный план · Выделены работы с нулевым резервом до финиша проекта</span>
        {plans.cpm.slack!=null && <span>Запас до целевого дедлайна · {plans.cpm.slack} раб. дн.</span>}</>}
    </div>}
    <div className="gt-legend" aria-label="Слои графика">
      {layers.map(([key,label])=><button type="button" key={key} aria-pressed={!hidden.has(key)}
        disabled={key===(recovery?'draft':'current')||key==='base'&&!baseline}
        onClick={()=>hide(toggle(hidden,key))}>
        <i className={'gantt-'+key}/>{key==='base'&&!baseline?'Не зафиксирован':label}
      </button>)}
    </div>
    <div ref={viewport} className="gantt-scroll" tabIndex={0} role="region" aria-label="Задачи и шкала времени"
      onScroll={sync}>
      <div className="gt-sheet" style={{width:panel+width,height:HEADER+rows.length*ROW}}>
        <div className="gt-head" style={{height:HEADER}}>
          <div className="gt-corner" style={{width:panel}}>Работы и вехи<small>{tasks.length}</small></div>
          <div className="gt-track" style={{left:panel}}>{axis.labels}</div>
        </div>
        <div className="gt-grid" style={{left:panel,top:HEADER}}>
          {axis.pieces}
          <div className="gt-today" style={{left:x(today)+px/2}} title={'Сегодня · '+dateText(today,true)}/>
          {project.target_date && <div className="gt-target" style={{left:x(project.target_date)+px}}
            title={'Целевой дедлайн · '+dateText(project.target_date,true)}/>}
        </div>
        <svg className="gt-edges" width={clipWidth} height={clipHeight}
          style={{left:panel+view.left,top:HEADER+first*ROW}}
          viewBox={`${view.left} ${first*ROW} ${clipWidth} ${clipHeight}`} aria-hidden>
          <defs><marker id={marker} markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto">
            <path d="M0 0 L6 3 L0 6Z" fill="currentColor"/>
          </marker></defs>
          {plan.edges.map((e:Row)=>{
            const i=positions.get('task/'+e.pred), j=positions.get('task/'+e.succ)
            if(i===undefined||j===undefined||((i<first||i>=last)&&(j<first||j>=last))) return null
            const a=plan.rows[e.pred], b=plan.rows[e.succ]
            if(!a?.finish||!b?.start)return null
            const sx=x(a.finish)+(plan.tasks[e.pred].kind==='milestone'?px/2+8:px)
            const ex=x(b.start)+(plan.tasks[e.succ].kind==='milestone'?px/2-8:0)
            return <path className="gantt-link" data-pred={e.pred} data-succ={e.succ} key={JSON.stringify([e.pred,e.succ])}
              d={arrow(sx,i*ROW+25,ex,j*ROW+25)} markerEnd={'url(#'+marker+')'}/>
          })}
        </svg>
        {rows.slice(first,last).map((row,i)=>render(row,i+first))}
      </div>
    </div>
    <div className="gt-help">
      <span>Перетащите полосу или её правый край. Для ввода дат откройте карточку.</span>
      {project.target_date && <span>Целевой дедлайн · {dateText(project.target_date,true)}</span>}
    </div>
  </section>
}
