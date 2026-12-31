import {useId, useMemo, useState, type FormEvent, type ReactNode} from 'react'
import {CalendarDays, Check, ChevronDown, CircleUserRound, FolderKanban, Layers, ListChecks,
  Plus, Settings2, Trash2, X} from 'lucide-react'
import {call, dateText, type Row, type State, type Action} from './types'
import './editor.css'

type Props = {
  table:string, initial:Row, state:State, preview:(action:Action)=>Promise<void>, close:()=>void
}
const forms = {
  projects: {icon:FolderKanban, create:'Новый проект', edit:'Изменить проект',
    fields:'title description goal initiator dri participants priority status start_date target_date calendar notes archived notify zone'},
  stages: {icon:Layers, create:'Новая фаза', edit:'Изменить фазу',
    fields:'title project_id notes sort_order dri status target_date archived'},
  tasks: {icon:ListChecks, create:'Новая задача', edit:'Изменить задачу',
    fields:'title description project_id stage_id kind dri co_executors controller initiator status priority anchor duration finish due_date control_date actual_start actual_finish progress remaining next_step expected_result waiting_for blocker_note archived incoming reminders notify'},
  contacts: {icon:CircleUserRound, create:'Новый контакт', edit:'Изменить контакт',
    fields:'name position organization details chat_id active notify confirmed notify_types'},
  settings: {icon:Settings2, create:'Настройки', edit:'Настройки', fields:'risk_days zone theme digest_time digest_enabled daily_overdue quiet_start quiet_end backup_enabled backup_hours backup_keep'},
}
const statuses:Record<string,string[]> = {
  projects:['Инициирован','В работе','На паузе','Завершён','Отменён'],
  stages:['Не начат','В работе','На паузе','Завершён'],
  tasks:['Новая','В работе','Ожидаем ответ','На проверке','Выполнена','Отменена'],
}
const priority = ['Низкий','Средний','Высокий','Критичный']
const weekdays = ['Пн','Вт','Ср','Чт','Пт','Сб','Вс']
const all = weekdays.map((_,i)=>i)
const standard = {weekdays:all.slice(0,5), exceptions:{}, source:'Ручной ввод'}
const integer = (v:string) => v === '' ? null : Number(v)

function Section({title, hint, children, expanded=false}:{
  title:string, hint?:string, children:ReactNode, expanded?:boolean
}){
  return <details open={expanded}>
    <summary><ChevronDown size={16} aria-hidden />{title}{hint && <small>{hint}</small>}</summary>
    <div className="ed-fields">{children}</div>
  </details>
}

function Remove({label, remove}:{label:string,remove:()=>void}){
  return <button type="button" className="ed-remove" onClick={remove} aria-label={label} title={label}>
    <Trash2 size={16} aria-hidden />
  </button>
}

export function CalendarFields({value,change}:{value:Row,change:(next:Row)=>void}){
  const [exceptions, setExceptions] = useState(()=>Object.entries(value.exceptions || {})
    .map(([date,work])=>({date,work:Boolean(work)})).sort((a,b)=>a.date.localeCompare(b.date)))
  const days:number[] = value.weekdays
  function update(next:typeof exceptions){
    setExceptions(next)
    change({...value,exceptions:Object.fromEntries(next.filter(e=>e.date).map(e=>[e.date,e.work]))})
  }
  const setDays = (weekdays:number[])=>change({...value,weekdays})
  return <div className="ed-wide ed-calendar">
    <div className="ed-chips" role="group" aria-label="Рабочие дни недели">
      {weekdays.map((name,i)=><button type="button" key={name} aria-pressed={days.includes(i)}
        onClick={()=>setDays(days.includes(i)?days.filter(d=>d!==i):[...days,i].sort())}>{name}</button>)}
      <button type="button" onClick={()=>setDays(standard.weekdays)}>Пн–пт</button>
      <button type="button" onClick={()=>setDays(all)}>Все дни</button>
    </div>
    <p>Праздники и переносы задаются вручную. Источник — {value.source || 'ручной ввод'}.</p>
    {exceptions.map((ex,i)=><div className="ed-inline" key={i}>
      <label>Дата исключения<input type="date" required value={ex.date}
        ref={input=>{input?.setCustomValidity(ex.date && exceptions.some((other,j)=>i!==j && ex.date===other.date)
          ? 'Укажите дату только один раз' : '')}}
        onChange={e=>update(exceptions.map((x,j)=>i===j?{...x,date:e.target.value}:x))}/></label>
      <label>Режим<select value={ex.work?'work':'off'}
        onChange={e=>update(exceptions.map((x,j)=>i===j?{...x,work:e.target.value==='work'}:x))}>
        <option value="off">Выходной</option><option value="work">Рабочий день</option>
      </select></label>
      <Remove label="Удалить исключение" remove={()=>update(exceptions.filter((_,j)=>i!==j))}/>
    </div>)}
    <button type="button" className="ed-add" onClick={()=>update([...exceptions,{date:'',work:false}])}>
      <Plus size={15}/> Исключение
    </button>
  </div>
}

function Contacts({caption,contacts,ids,onChange}:{
  caption:string, contacts:Row[], ids:string[], onChange:(ids:string[])=>void
}){
  const eligible = contacts.filter(c=>c.active!==false || ids.includes(c.id))
  return <fieldset className="ed-wide ed-people">
    <legend>{caption}</legend>
    <div>{eligible.map(c=><label key={c.id} className="ed-check">
      <input type="checkbox" checked={ids.includes(c.id)}
        onChange={e=>onChange(e.target.checked?[...ids,c.id]:ids.filter(k=>k!==c.id))}/>
      {c.label}
    </label>)}</div>
  </fieldset>
}

function Reminders({items,change,project}:{items:Row[],change:(next:Row[])=>void,project:boolean}){
  return <Section title="Напоминания" hint={items.length?String(items.length):undefined}>
    <div className="ed-wide">
      <p>Указанное время действует только для «Входящих». Напоминания исполнителю в MAX включаются в «Настройки → MAX Sender → Автоотправка при запуске».</p>
      {items.map((item,i)=>{
        const set = (values:Row)=>change(items.map((r,j)=>i===j?{...r,...values}:r))
        return <div className="ed-inline" key={i}>
          <label>Ориентир<select value={item.source} onChange={e=>set({source:e.target.value,date:null,days:0})}>
            <option value="due">{project?'Актуальный срок':'Срок задачи'}</option>
            <option value="control">Контрольная дата</option><option value="date">Точная дата</option>
          </select></label>
          {item.source==='date'
            ? <label>Дата<input type="date" required value={item.date||''} onChange={e=>set({date:e.target.value})}/></label>
            : <label>За сколько дней<input type="number" min={0} max={36500} required value={item.days??''}
                onChange={e=>set({days:integer(e.target.value)})}/></label>}
          <label>Время<input required type="time" value={item.time} onChange={e=>set({time:e.target.value})}/></label>
          <Remove label="Удалить напоминание" remove={()=>change(items.filter((_,j)=>i!==j))}/>
        </div>
      })}
      <button type="button" className="ed-add" onClick={()=>change([...items,{source:'due',days:0,time:'09:00'}])}>
        <Plus size={15}/> Добавить напоминание
      </button>
    </div>
  </Section>
}

const kinds:Record<string,string> = {assignment:'Назначение',due:'Близкий срок',overdue:'Просрочка',current:'Изменение плана',
  forecast:'Изменение прогноза'}

export function Editor({table,initial,state,preview,close}:Props){
  const form = forms[table as keyof typeof forms]
  const Icon = form.icon
  const [opened] = useState(state)
  const [version] = useState(state.version)
  const [data,setData] = useState<Row>(()=>{
    const defaults:Record<string,Row> = {
      projects:{priority:'Средний',status:statuses.projects[0]},
      stages:{status:statuses.stages[0]},
      tasks:{kind:'work',status:statuses.tasks[0],priority:'Средний',progress:0,
        project_id:null, dri:'me',notify:true},
      contacts:{active:true},
      settings:{theme:'light',risk_days:3,digest_time:'09:00',digest_enabled:true,backup_enabled:true,backup_hours:24,backup_keep:7,quiet_start:'22:00',quiet_end:'08:00',zone:'',...state.settings},
    }
    const source = {...(!initial.id?defaults[table]:{}),...initial}
    if(initial.requested_status){
      source.status=initial.requested_status
      if(initial.requested_status==='Выполнена')Object.assign(source,{actual_finish:opened.projects.find(p=>p.id===initial.project_id)?.today||opened.today,progress:100,remaining:null})
    }
    const fields = form.fields.split(' ')
    return Object.fromEntries(Object.entries(source).filter(([k])=>fields.includes(k)||k==='id'&&source.id))
  })
  const [busy,setBusy] = useState(false)
  const [resize,setResize] = useState(false)
  const [detail,details] = useState(Boolean(initial.needs_resolution||initial.kind==='milestone'||initial.requested_status||initial.maxSetup))
  const [routeNote,routeMessage] = useState('')
  async function currentChat(){
    try {
      const {chat}=await call({op:'max_session',action:'chat'})
      change({chat_id:chat,confirmed:false,notify:false})
      routeMessage('Сверьте ID и получателя. Привязка сохранится после подтверждения.')
    }catch(e){routeMessage((e as Error).message)}
  }
  const [deadline,due] = useState<string>(initial.finish||'')
  const heading = useId()
  const change = (patch:Row)=>setData(prev=>({...prev,...patch}))
  const set = (key:string,value:any)=>change({[key]:value})
  const contacts = useMemo<Row[]>(()=>{
    const names = new Map<string,number>()
    for (const c of opened.contacts) names.set(c.name,(names.get(c.name)??0)+1)
    return opened.contacts.map(c=>({...c,label:[c.name,c.organization,c.position,
      (names.get(c.name)??0)>1?'#'+c.id.slice(-6):'',c.active===false?'в архиве':''].filter(Boolean).join(' · ')}))
  },[opened])
  const pid = data.project_id
  const milestone = data.kind==='milestone'
  const current = opened.plans[pid]?.current?.rows[data.id]
  const forecast = opened.plans[pid]?.forecast?.rows[data.id]
  const links:Row[] = data.incoming ?? opened.edges.filter(e=>e.succ===data.id).map(({pred,lag})=>({pred,lag}))
  const parents = opened.tasks.filter(t=>t.project_id===pid && t.id!==data.id)
  const project = opened.projects.find(p=>p.id===pid)
  const finishMode = resize && !milestone
  const movedDeadline = !milestone && deadline && deadline!==initial.finish
  const usesDates = finishMode || data.anchor!==initial.anchor || data.duration!==initial.duration
  const maxFact = project?.zone ? project.today || opened.plans[pid]?.as_of : opened.today

  async function submit(event?:FormEvent,complete=false){
    event?.preventDefault()
    if(busy) return
    const draft = {...data}
    if(table==='tasks'){
      if(!pid){
        for(const field of ['stage_id','anchor','duration','finish','incoming']) delete draft[field]
        draft.kind = 'work'
      }else{
        delete draft.due_date
        if(milestone){draft.duration=0; draft.remaining=null}
        if(movedDeadline&&!usesDates){
          delete draft.anchor;delete draft.duration;delete draft.finish
          draft.planned_due=deadline
        }else if(finishMode) delete draft.duration
        else delete draft.finish
      }
    }
    if(draft.id){
      for(const field of Object.keys(draft)){
        if(field!=='id' && draft[field]===initial[field]) delete draft[field]
      }
      // Changing the destination cleared both flags. The new confirmation is
      // meaningful even when the previous destination was also confirmed.
      if(table==='contacts' && draft.chat_id!==undefined){
        draft.confirmed=!!data.confirmed
        draft.notify=!!data.confirmed&&!!data.notify
      }
    }
    setBusy(true)
    const done=table==='tasks'&&initial.id&&initial.status!=='Выполнена'&&(complete||
      (data.status==='Выполнена'&&data.actual_finish===maxFact))
    try { await preview({kind:done?'complete':'save',table,data:draft,version}) }
    finally { setBusy(false) }
  }

  function text(key:string,caption:string,wide=false,required=false,disabled=false){
    return <label className={wide?'ed-wide':''}>{caption}
      <input value={data[key]??''} required={required} disabled={disabled} autoFocus={required && !disabled}
        maxLength={key==='title'||key==='name'?255:100000} onChange={e=>set(key,e.target.value)}/>
    </label>
  }
  function area(key:string,caption:string){
    return <label className="ed-wide">{caption}
      <textarea rows={2} value={data[key]??''} onChange={e=>set(key,e.target.value)}/>
    </label>
  }
  function date(key:string,caption:string,required=false,min?:string,max?:string){
    return <label>{caption}<input type="date" value={data[key]??''} required={required}
      min={min||undefined} max={max||undefined} onChange={e=>set(key,e.target.value||null)}/></label>
  }
  function count(key:string,caption:string,min:number,max?:number,required=false){
    return <label>{caption}<input type="number" min={min} max={max} required={required}
      value={data[key]??''} onChange={e=>set(key,integer(e.target.value))}/></label>
  }
  function select(key:string,caption:string,choices:string[],required=true){
    const values = data[key] && !choices.includes(data[key])?[data[key],...choices]:choices
    return <label>{caption}<select value={data[key]??''} required={required}
      onChange={e=>{
        const status=e.target.value
        if(table==='tasks'&&key==='status'&&status==='Выполнена'){
          change({status,actual_finish:maxFact,progress:100,remaining:null});details(true)
        }else if(table==='tasks'&&key==='status'&&data.status==='Выполнена'){
          change({status,actual_finish:null,progress:initial.status==='Выполнена'?0:initial.progress||0})
        }else set(key,status)
      }}>
      {!data[key] && <option value="">Не выбрано</option>}
      {values.map(v=><option key={v}>{v}</option>)}
    </select></label>
  }
  function person(key:string,caption:string,required=false){
    return <label>{caption}<select value={data[key]??''} required={required} onChange={e=>set(key,e.target.value||null)}>
      <option value="">Не назначен</option>
      {contacts.filter(c=>c.active!==false || c.id===data[key]).map(c=><option key={c.id} value={c.id}>{c.label}</option>)}
    </select></label>
  }
  function check(key:string,label:string,disabled=false){
    return <label className="ed-check"><input type="checkbox" checked={Boolean(data[key])}
      disabled={disabled} onChange={e=>key==='confirmed'&&!e.target.checked
        ?change({confirmed:false,notify:false}):set(key,e.target.checked)}/>{label}</label>
  }
  function projectSelect(){
    return <label>Проект<select value={pid||''} required={table==='stages'} disabled={Boolean(data.id)}
      onChange={e=>{
        const project_id = e.target.value||null
        if(table==='stages') return set('project_id',project_id)
        change({project_id,stage_id:null,incoming:[],dri:project_id?data.dri:data.dri||'me'})
      }}>
      <option value="">{table==='tasks'?'Без проекта':'Выберите проект'}</option>
      {opened.projects.filter(p=>!p.archived || p.id===pid).map(p=><option value={p.id} key={p.id}>{p.title}</option>)}
    </select></label>
  }
  const zone = <label className="ed-wide">Часовой пояс
    <input placeholder={table==='settings'?'Системный часовой пояс':'Из настроек приложения'}
      value={data.zone||''} onChange={e=>set('zone',e.target.value)}/>
    <small>Например, Europe/Moscow или UTC</small>
  </label>
  const notify = check('notify','Разрешить уведомления участникам')
  const detailButton=<button type="button" className="link" aria-expanded={detail} onClick={()=>details(!detail)}>
    <ChevronDown size={16}/>{detail?'Свернуть подробности':'Дополнительные параметры'}</button>
  const taskForm = table==='tasks' && <>
    <div className="ed-fields">
      {text('title','Название',true,true)}
      {projectSelect()}
      {pid && <label>Фаза<select value={data.stage_id||''} onChange={e=>set('stage_id',e.target.value||null)}>
        <option value="">Без фазы</option>
        {opened.stages.filter(s=>s.project_id===pid&&(!s.archived||s.id===data.stage_id))
          .map(s=><option key={s.id} value={s.id}>{s.title}</option>)}
      </select></label>}
      {!pid && date('due_date','Срок',true)}
      {pid&&!milestone&&(!detail||movedDeadline)&&<label>Срок<input type="date" value={deadline}
        disabled={usesDates} onChange={e=>due(e.target.value)}/></label>}
      {person('dri','Ответственный',!pid)}
      {select('status','Статус',statuses.tasks)}
      {!data.id&&notify}
      {detail&&<>{date('control_date','Контрольная дата')}{select('priority','Приоритет',priority)}{area('description','Описание')}</>}
      {pid&&!milestone&&usesDates&&<p className="ed-wide">Срок рассчитывается по началу и длительности или дате окончания в дополнительных параметрах.</p>}
      {!detail&&pid&&!usesDates&&!milestone&&<p className="ed-wide">{initial.id?'Изменение срока сдвинет работу с сохранением длительности.':'Новая работа займёт один рабочий день. Длительность и связи можно задать в дополнительных параметрах.'}</p>}
      {initial.actual_start&&<p className="ed-wide">Фактический старт · {dateText(initial.actual_start,true)}{initial.handover?' · после завершения предшественников':''}</p>}
      {initial.actual_finish&&<p className="ed-wide">Завершено · {dateText(initial.actual_finish,true)}</p>}
    </div>
    {detailButton}
    {detail&&<>
    {pid && <Section title="Актуальный план" expanded>
      <label>Тип<select value={data.kind} onChange={e=>set('kind',e.target.value)}>
        <option value="work">Работа</option><option value="milestone">Веха</option>
      </select></label>
      {date('anchor',milestone?'Дата вехи':'Начало по плану',finishMode && !current?.start)}
      {milestone?<p className="ed-wide">Веха занимает 0 рабочих дней.</p>:<>
        {finishMode?date('finish','Окончание по плану',true):count('duration','Длительность, раб. дн.',1,36500)}
        <label className="ed-check"><input type="checkbox" checked={resize} onChange={e=>{
          setResize(e.target.checked)
          if(e.target.checked && !data.finish) set('finish',current?.finish||null)
        }}/>Указать дату окончания</label>
      </>}
      {current && <p className="ed-wide ed-plan"><CalendarDays size={15}/>
        <span>Срок по плану {dateText(current.finish,true)}</span>
        <span>Прогноз {dateText(forecast?.finish,true)}</span>
      </p>}
    </Section>}
    {pid && <Section title="Предшественники" hint={String(links.length)} expanded={Boolean(initial.needs_resolution)}>
      <div className="ed-wide">
        <p>Начало после завершения всех указанных работ. Лаг задаётся в рабочих днях.</p>
        {initial.needs_resolution && <p className="ed-warning">Проверьте связи после импорта.
          {!links.length && <label className="ed-check"><input type="checkbox" checked={Array.isArray(data.incoming)}
            onChange={e=>set('incoming',e.target.checked?[]:undefined)}/>Подтверждаю отсутствие связей</label>}
        </p>}
        {links.map((edge,i)=>{
          const edit = (patch:Row)=>set('incoming',links.map((x,j)=>j===i?{...x,...patch}:x))
          return <div key={i} className="ed-inline">
            <label>Предшественник<select required value={edge.pred} onChange={e=>edit({pred:e.target.value})}>
              <option value="">Выберите работу</option>
              {parents.filter(t=>t.id===edge.pred||(!t.archived&&!links.some(x=>x.pred===t.id)))
                .map(t=><option key={t.id} value={t.id}>{t.title}{t.archived?' · в архиве':''}</option>)}
            </select></label>
            <label>Лаг<input min={0} required type="number" value={edge.lag??''}
              onChange={e=>edit({lag:integer(e.target.value)})}/></label>
            <Remove label="Удалить связь" remove={()=>set('incoming',links.filter((_,j)=>j!==i))}/>
          </div>
        })}
        <button type="button" className="ed-add" disabled={!parents.some(t=>!t.archived&&!links.some(e=>e.pred===t.id))}
          onClick={()=>set('incoming',[...links,{pred:'',lag:0}])}><Plus size={15}/> Добавить связь</button>
      </div>
    </Section>}
    <Section title="Факт и прогресс" expanded={data.status==='Выполнена'||Boolean(data.actual_finish)}>
      {date('actual_start','Фактическое начало',false,undefined,maxFact)}
      {date('actual_finish','Фактическое завершение',data.status==='Выполнена' &&
        (initial.status!=='Выполнена'||Boolean(initial.actual_finish)),data.actual_start,maxFact)}
      {count('progress','Прогресс, %',0,100,data.progress!==undefined)}
      {pid && !milestone && count('remaining','Остаток, раб. дн.',1,36500)}
      {data.actual_finish && data.status!=='Выполнена' &&
        <p className="ed-wide ed-warning">Для фактического завершения нужен статус «Выполнена».</p>}
    </Section>
    <Section title="Участники и ход работы" expanded={!!initial.maxSetup}>
      {person('initiator','Инициатор')}{person('controller','Контролёр')}
      <Contacts caption="Соисполнители" contacts={contacts} ids={data.co_executors||[]}
        onChange={ids=>set('co_executors',ids)}/>
      {text('next_step','Следующий шаг',true)}{text('expected_result','Ожидаемый результат',true)}
      {text('waiting_for','Чей ответ ожидается')}{text('blocker_note','Что мешает работе')}
      {data.id&&notify}
    </Section>
    <Reminders items={data.reminders||[]} change={next=>set('reminders',next)} project={Boolean(pid)}/>
    </>}
  </>

  return <form className="editor" aria-labelledby={heading} onSubmit={e=>submit(e)}
    onInvalidCapture={e=>{const panel=(e.target as HTMLElement).closest('details'); if(panel) panel.open=true}}>
    <header>
      <span className="ed-icon"><Icon size={20} aria-hidden/></span>
      <h2 id={heading}>{data.id?form.edit:form.create}</h2>
      <button type="button" onClick={close} aria-label="Закрыть форму"><X size={20}/></button>
    </header>
    <div className="ed-body">
      {table==='projects' && <>
        <div className="ed-fields">
          {text('title','Название',true,true)}
          {person('dri','Ответственный')}{date('target_date','Целевой дедлайн')}
          {detail&&<>{person('initiator','Инициатор')}{date('start_date','Дата начала')}
          {select('status','Статус',statuses.projects)}{select('priority','Приоритет',priority)}
          {text('goal','Цель и результат',true)}{area('description','Описание')}</>}
        </div>
        {detailButton}
        {detail&&<>
        <Section title="Рабочий календарь" hint={data.calendar?.version?'Версия '+data.calendar.version:undefined}>
          <CalendarFields value={data.calendar||standard} change={next=>set('calendar',next)}/>
          {zone}
        </Section>
        <Section title="Участники и заметки" expanded={!!initial.maxSetup}>
          <Contacts caption="Участники" contacts={contacts} ids={data.participants||[]}
            onChange={ids=>set('participants',ids)}/>
          {area('notes','Заметки')}{notify}
        </Section>
        </>}
      </>}
      {table==='stages' && <div className="ed-fields">
        {text('title','Название',true,true)}
        {projectSelect()}{count('sort_order','Порядок',0,1_000_000,data.sort_order!==undefined)}
        {person('dri','Ответственный')}{date('target_date','Контрольная дата')}
        {select('status','Статус',statuses.stages)}
        {area('notes','Методические подсказки')}
      </div>}
      {taskForm}
      {table==='contacts' && <>
        <div className="ed-fields">
          {text('name','ФИО',true,true,data.id==='me')}
          {text('position','Должность')}{text('organization','Организация')}
          {area('details','Контактные данные')}
          {data.id!=='me' && check('active','Активный контакт')}
        </div>
        <Section title="MAX" hint={data.chat_id?'':'Не настроено'} expanded>
          <label className="ed-wide">ID чата MAX<input type="text" autoComplete="off" value={data.chat_id||''}
            pattern="0|-?[1-9][0-9]*" title="Введите ID чата без ссылки и ведущих нулей. Допустим отдельный 0."
            onChange={e=>change({chat_id:e.target.value,confirmed:false,notify:false})}/></label>
          {data.chat_id && <>
            {check('confirmed','Проверил получателя и ID чата')}
            {check('notify','Разрешить уведомления для этого контакта',!data.confirmed)}
          </>}
          <p className="ed-wide">ID — число в конце адреса чата в MAX Web. Сохраните знак минус, если он есть. Для адреса с окончанием /0 укажите 0. Вход доступен в разделе «Настройки → MAX Sender».</p>
          {initial.maxSetup&&<><button type="button" className="btn ed-wide" onClick={currentChat}>Подставить ID открытого чата MAX</button>
          {routeNote&&<p role="status" className="ed-wide">{routeNote}</p>}</>}
          {data.notify && Object.entries(kinds).map(([key,label])=>{
            const current:string[]=data.notify_types??Object.keys(kinds)
            return <label className="ed-check" key={key}>
              <input type="checkbox" checked={current.includes(key)} onChange={e=>set('notify_types',e.target.checked?
                [...current,key]:current.filter(k=>k!==key))}/>{label}
            </label>
          })}
        </Section>
      </>}
      {table==='settings' && <div className="ed-fields">
        <label>Оформление<select value={data.theme} onChange={e=>set('theme',e.target.value)}>
          <option value="light">Светлое</option><option value="dark">Тёмное</option>
        </select></label>
        {count('risk_days','Горизонт риска, дней',0,365,true)}
        {zone}
        {check('digest_enabled','Утренняя сводка')}
        <label>Время дайджеста<input required type="time" value={data.digest_time}
          onChange={e=>set('digest_time',e.target.value)}/></label>
        <p className="ed-wide">Время дайджеста относится только к «Входящим». MAX проверяет сводки и сроки при запуске приложения.</p>
        {check('daily_overdue','Ежедневно напоминать о просрочке')}
        <p>Повтор действует и в MAX, если включены напоминания «Срок истёк». Не чаще раза в день при запуске вне тихих часов.</p>
        <label>Тихие часы с<input required type="time" value={data.quiet_start}
          onChange={e=>set('quiet_start',e.target.value)}/></label>
        <label>Тихие часы до<input required type="time" value={data.quiet_end}
          onChange={e=>set('quiet_end',e.target.value)}/></label>
        <h3 className="ed-wide">Резервные копии</h3>
        {check('backup_enabled','Автоматическое копирование')}<span/>
        {count('backup_hours','Период, часов',1,720,true)}
        {count('backup_keep','Сколько автокопий хранить',1,100,true)}
        <p className="ed-wide">Ограничение касается только автоматических копий этого профиля.</p>
        <p className="ed-wide">Папка данных</p><code className="ed-wide">{opened.profile}</code>
      </div>}
      {data.id && ['projects','stages','tasks'].includes(table) &&
        <div className="ed-archive">{check('archived','В архиве')}</div>}
      {version!==state.version && <p role="status" className="ed-warning">Данные изменились во время редактирования.</p>}
    </div>
    <footer>
      {data.id&&['projects','tasks','stages'].includes(table)?
        <button type="button" className="link delete-item" disabled={busy}
          onClick={()=>preview({kind:'trash',table,id:data.id,version})}><Trash2 size={16}/>Удалить</button>:
        <small>Перед записью откроется проверка изменений</small>}
      {table==='tasks'&&initial.active&&!data.archived&&<button type="button" className="btn task-check" disabled={busy}
        onClick={()=>submit(undefined,true)}><Check/>Выполнено</button>}
      <button type="button" className="btn" onClick={close}>Отмена</button>
      <button type="submit" className="primary" disabled={busy}>{busy?'Проверка…':'Сохранить'}</button>
    </footer>
  </form>
}
