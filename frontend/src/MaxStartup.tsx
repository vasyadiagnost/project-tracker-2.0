import {useEffect, useRef, useState} from 'react'
import {CalendarDays, Check, Eye, History, RefreshCw, ShieldCheck, Square, Users, X} from 'lucide-react'
import {call, type Open, type Row, type State} from './types'
import {Modal} from './ui'
import {
  attemptLabels, categories, previewGroups, selected, stamp, summary, weekdays,
  type Attempt, type Resolution, type StartupConfig, type StartupPreview,
  type StartupRequest, type StartupStatus,
} from './maxStartupModel'
import './maxStartup.css'

type Props = {state:State, open:Open, saved:boolean, loginOpen:boolean}
type Review = {config:StartupConfig, snapshot:StartupPreview, version:number, revision:string}
type Toggle = Exclude<keyof StartupConfig,'days'|'recipients'>
const permissions:Record<string,string> = {
  assignment:'Назначение',due:'Близкий срок',overdue:'Просрочка',current:'Изменение плана',forecast:'Изменение прогноза'
}

function contactHint(contact:Row){
  if(!contact.active)return 'Контакт в архиве'
  if(!contact.chat_id)return 'Не указан ID чата'
  if(!contact.confirmed)return 'Подтвердите ID чата'
  if(!contact.notify)return 'Уведомления для контакта выключены'
  const allowed = Object.keys(permissions).filter(key=>
    (!contact.notify_types||contact.notify_types.includes(key))&&
    (contact.id==='me'||(key!=='current'&&key!=='forecast')))
  return allowed.map(key=>permissions[key]).join(' · ') || 'Нет разрешённых категорий'
}

function Options({state,config,change,open,disabled}:{
  state:State,config:StartupConfig,change:(patch:Partial<StartupConfig>)=>void,open:Open,disabled:boolean
}){
  const [query,search] = useState('')
  const contacts = state.contacts.filter(c=>c.active||config.recipients.includes(c.id))
  const text = query.trim().toLocaleLowerCase()
  const recipients = contacts.filter(c=>!text||[c.name,c.organization,c.chat_id].join(' ').toLocaleLowerCase().includes(text))
  const missing = config.recipients.filter(id=>!contacts.some(c=>c.id===id))
  function toggle(key:Toggle,sub=false){
    return <label className={sub?'ma-option ma-sub':'ma-option'}>
      <input type="checkbox" checked={config[key]} disabled={disabled||sub&&!config.reminders}
        onChange={event=>change({[key]:event.target.checked})}/>{categories[key]}
    </label>
  }
  return <>
    <div className="ma-options">
      <fieldset disabled={disabled}>
        <legend>Сводки</legend>
        {toggle('owner')}
        <small>Обзор разрешённых работ всех проектов получит только «Я» в своём личном чате.</small>
        {toggle('personal')}
        <small>Каждому основному ответственному — только его открытые поручения.</small>
        <div className="ma-days" role="group" aria-label="Дни сводок">
          {weekdays.map((label,i)=><button type="button" key={label} aria-pressed={config.days.includes(i)}
            onClick={()=>change({days:selected(config.days,i,!config.days.includes(i)).sort()})}>{label}</button>)}
        </div>
        <small>В эти дни можно получить одну сводку. Выбор также определяет, когда сообщить о сроке, выпавшем на выходной.</small>
      </fieldset>
      <fieldset disabled={disabled}>
        <legend>Сроки</legend>
        {toggle('reminders')}
        <small>В будни проверяются независимо от дней сводок. Для выходного учитывается первый выбранный день с даты срока.</small>
        {toggle('today',true)}{toggle('overdue',true)}{toggle('soon',true)}
        <small>Настройки → Общие → Изменить настройки · горизонт {state.settings.risk_days??3} дн. · ежедневный повтор просрочки {state.settings.daily_overdue?'включён':'выключен'}.</small>
      </fieldset>
    </div>
    <div className="ma-split">
      <h3><Users size={17} aria-hidden/>Адресаты · выбрано {config.recipients.length}</h3>
      {contacts.length>5&&<input type="search" aria-label="Поиск адресатов" placeholder="Имя, организация или чат"
        value={query} onChange={event=>search(event.target.value)}/>}
    </div>
    <p>Отметьте каждого адресата отдельно, включая «Я». Разрешение на ручное сообщение само по себе автоотправку не включает.</p>
    <div className="ma-audience" role="group" aria-label="Адресаты автоотправки">
      {recipients.map(c=>{
        const checked = config.recipients.includes(c.id)
        const canSelect = c.active && c.confirmed && !!c.chat_id && c.notify
        return <div key={c.id} className="ma-contact">
          <label>
            <input type="checkbox" checked={checked} disabled={disabled||!canSelect&&!checked}
              aria-label={'Автоотправка · '+c.name+(c.chat_id?' · чат '+c.chat_id:'')}
              onChange={e=>change({recipients:selected(config.recipients,c.id,e.target.checked)})}/>
            <span><bdi>{c.name}</bdi>{c.organization&&' · '+c.organization}
              {c.chat_id&&<span className="ma-chat">Чат <bdi>{c.chat_id}</bdi></span>}
              <small>{contactHint(c)}</small></span>
          </label>
          <button type="button" disabled={disabled} className="link" aria-label={'Изменить чат и категории · '+c.name}
            onClick={()=>open('contacts',{...c,maxSetup:true})}>Чат и категории</button>
        </div>
      })}
      {!recipients.length&&<p>Нет подходящих контактов.</p>}
      {!!missing.length&&<button className="link" disabled={disabled}
        onClick={()=>change({recipients:config.recipients.filter(id=>!missing.includes(id))})}>Убрать отсутствующие контакты · {missing.length}</button>}
    </div>
    <details className="ma-help">
      <summary>Как категории ограничивают сообщения</summary>
      <p>«Близкий срок» разрешает сообщения о сегодняшних и ближайших сроках. «Просрочка» отвечает за истёкшие сроки.
        Для остальных открытых поручений нужно «Назначение». Руководитель также может разрешить «Изменение плана» и «Изменение прогноза».</p>
      <p>Нужны разрешения задачи и её проекта. Укажите проверенный личный чат каждого адресата. Один и тот же чат у нескольких контактов создаёт неоднозначность.
        При смене чата или повторном сохранении входа проверьте настройки и подтвердите согласие заново.</p>
    </details>
  </>
}

function ReviewDialog({review,state,block,busy,error,save,close}:{
  review:Review,state:State,block:string,busy:boolean,error:string,save:()=>void,close:()=>void
}){
  const [accepted,agree] = useState(false)
  const {config,snapshot} = review
  const groups = previewGroups(snapshot.parts)
  const permitted = snapshot.allowed && !!snapshot.token && !block
  return <Modal label="Что будет отправлено" close={close}>
    <section className="ma-dialog">
      <header><h2>Что будет отправлено</h2>
        <button className="icon" aria-label="Закрыть предпросмотр" disabled={busy} onClick={close}><X size={18}/></button>
      </header>
      <div className="ma-content">
        <p>Предпросмотр на сегодня. MAX не открывается. Сохранение согласия ничего не отправит. При следующем запуске данные будут рассчитаны заново.</p>
        <p className="ma-config">{summary(config)||'Типы сообщений не выбраны'}</p>
        {config.reminders&&<p>Напоминания проверяются в будни. Дни для переноса выходных сроков · {weekdays.filter((_,i)=>config.days.includes(i)).join(', ')||'не выбраны'}.</p>}
        <small>Тихие часы · {state.settings.quiet_start||'22:00'}–{state.settings.quiet_end||'08:00'} · {state.settings.zone||'Системный часовой пояс'}.
          Горизонт · {state.settings.risk_days??3} дн. Ежедневный повтор просрочки {state.settings.daily_overdue?'включён':'выключен'}.</small>
        <h3>Выбранные личные чаты</h3>
        <ul>{config.recipients.map(id=>{
          const c = state.contacts.find(item=>item.id===id)
          return <li key={id}>{c?<><bdi>{c.name}</bdi> · ID чата <bdi>{c.chat_id||'не указан'}</bdi></>:'Контакт недоступен'}</li>
        })}</ul>
        {snapshot.reason&&<p className="notice">{snapshot.reason}</p>}
        {snapshot.skipped.length>0&&<div className="ma-skipped"><h3>Причины пропусков</h3>
          <ul>{snapshot.skipped.map((reason,i)=><li key={i}>{reason}</li>)}</ul></div>}
        {!!snapshot.deferred?.length&&<div className="ma-deferred">
          <h3>Просрочки в другой день рассылки</h3>
          <p>Это просроченные на сегодня поручения, которые соответствуют разрешениям для выбранного дня.
            Их список пересчитывается при запуске. Закрытые к тому времени задачи не попадут в рассылку.</p>
          {snapshot.deferred.map((group,i)=><div className="ma-overdue" key={i}>
            <strong><bdi>{group.recipient}</bdi> · чат <bdi>{group.chat}</bdi></strong>
            <ul>{group.overdue.map((title,k)=><li key={k}>{title}</li>)}</ul>
          </div>)}
        </div>}
        {!groups.length&&<p>По выбранным условиям на сегодня нет сообщений.</p>}
        {groups.map((group,i)=><article key={i} className="ma-group">
          <h3><bdi>{group.recipient}</bdi> · чат <bdi>{group.chat}</bdi></h3>
          {group.overdue.length>0&&<div className="ma-overdue">
            <strong>Уже просрочено</strong>
            <ul>{group.overdue.map((item,k)=><li key={k}>{item}</li>)}</ul>
          </div>}
          {group.parts.map(part=><div key={part.part}>
            <small>Точный текст · часть {part.part} из {part.total}</small>
            <pre>{part.text}</pre>
          </div>)}
        </article>)}
      </div>
      <footer>
        {error&&<p className="error" role="alert">{error}</p>}
        {block?<p role="alert" className="notice">{block}</p>:
          permitted?<label className="ma-agree">
            <input type="checkbox" disabled={busy} checked={accepted} onChange={e=>agree(e.target.checked)}/>
            <span>Подтверждаю текущий аккаунт MAX, личные чаты и выбранные категории. Если профиль восстанавливался, история сверена.
              Разрешаю автоотправку при следующих запусках без подтверждения каждого сообщения.</span>
          </label>:<p>Включение недоступно. Проверьте условия и разрешения.</p>}
        <div className="actions">
          <button className="btn" disabled={busy} onClick={close}>Назад</button>
          {permitted&&<button className="primary" disabled={!accepted||busy} onClick={()=>{if(accepted)save()}}>
            <Check aria-hidden/>Подтвердить и включить</button>}
        </div>
      </footer>
    </section>
  </Modal>
}

function Journal({status,zone,busy,inspect}:{
  status:StartupStatus,zone:string,busy:boolean,inspect:(row:Attempt)=>void
}){
  const {last,history} = status
  const unresolved = history.filter(item=>item.review)
  function row(item:Attempt){
    return <article className="ma-entry" key={item.id}>
      <div>
        <strong><bdi>{item.recipient}</bdi></strong> · часть {item.part} из {item.total}
        <small>{stamp(item.time,zone)} · {attemptLabels[item.status]||'Исход не определён'}</small>
        {item.reason&&<p>{item.reason}</p>}
      </div>
      {item.review&&<button className="btn" disabled={busy} onClick={()=>inspect(item)}>Сверить исход</button>}
    </article>
  }
  return <section className="ma-journal" aria-label="Итог запуска и журнал">
    <h3><History size={17} aria-hidden/>Последний запуск</h3>
    {!last?<p>Сведений о запуске пока нет.</p>:<>
      <div className="ma-counts">
        <time dateTime={last.time}>{stamp(last.time,zone)}</time>
        <span>Обработано адресатов <b>{last.processed}</b></span>
        <span>Команд отправки <b>{last.submitted}</b></span>
        <span>Спорных исходов <b>{last.unknown}</b></span>
      </div>
      {last.reasons.length>0&&<ul>{last.reasons.map((reason,i)=><li key={i}>{reason}</li>)}</ul>}
    </>}
    {unresolved.length>0&&<div className="ma-open">
      <strong>Требует проверки · {unresolved.length}</strong>
      <p>Повтор этих частей заблокирован. Сверьте каждую с чатом и черновиком в MAX.</p>
      {unresolved.map(row)}
    </div>}
    <details className="ma-history">
      <summary>Журнал автоотправки · {history.length}</summary>
      <p>Команда отправки не подтверждает доставку или прочтение. Спорные части показаны отдельно выше.</p>
      {history.filter(item=>!item.review).map(row)}
    </details>
  </section>
}

function ResolveDialog({attempt,zone,resolve,close,busy,error}:{
  attempt:Attempt,zone:string,resolve:(action:Resolution)=>void,close:()=>void,busy:boolean,error:string
}){
  const [action,choose] = useState<Resolution>()
  const [accepted,approve] = useState(false)
  const retry = action==='retry'
  return <Modal label="Сверка отправки MAX" close={close}>
    <section className="ma-dialog">
      <header><h2>Сверка отправки MAX</h2>
        <button className="icon" aria-label="Закрыть сверку" disabled={busy} onClick={close}><X size={18}/></button>
      </header>
      <div className="ma-content">
        <h3><bdi>{attempt.recipient}</bdi> · часть {attempt.part} из {attempt.total}</h3>
        <p>{stamp(attempt.time,zone)} · {attempt.reason||'Результат неизвестен'}</p>
        <p>Проверьте чат и черновик в MAX. Если исход неясен, оставьте часть на проверке.</p>
        <fieldset disabled={busy}>
          <legend>Результат сверки</legend>
          {(['submitted','retry'] as const).map(value=><label key={value} className="ma-option">
            <input type="radio" name="max-operation" checked={action===value}
              onChange={()=>{choose(value);approve(false)}}/>
            {value==='submitted'?'Сообщение есть в чате':'Сообщения в чате нет'}
          </label>)}
        </fieldset>
        {action&&<p className={retry?'notice':''}>
          {retry?'Повтор может создать дубль. При следующем подходящем запуске трекер проверит актуальность сведений. Сейчас сообщение не отправляется.':
            'После подтверждения эта часть будет отмечена как проверенная. Повтора не будет.'}
        </p>}
      </div>
      <footer>
        {error&&<p className="error" role="alert">{error}</p>}
        {action&&<label className="ma-agree">
          <input type="checkbox" checked={accepted} disabled={busy} onChange={e=>approve(e.target.checked)}/>
          {retry?'Проверил чат и черновик, понимаю риск дубля и разрешаю повтор':'Проверил чат и подтверждаю наличие сообщения'}
        </label>}
        <div className="actions">
          <button className="btn" disabled={busy} onClick={close}>Оставить на проверке</button>
          {action&&<button className="primary" disabled={!accepted||busy} onClick={()=>{if(accepted)resolve(action)}}>
            {retry?'Разрешить повтор':'Подтвердить сверку'}</button>}
        </div>
      </footer>
    </section>
  </Modal>
}

export function MaxStartup({state,open,saved,loginOpen}:Props){
  const [data,setData] = useState<StartupStatus>()
  const [draft,setDraft] = useState<StartupConfig>()
  const [review,show] = useState<Review>()
  const [attempt,inspect] = useState<Attempt>()
  const [busy,lock] = useState(false)
  const [error,fail] = useState('')
  const [notice,notify] = useState('')
  const [reading,problem] = useState('')
  const [refresh,check] = useState(0)
  const active = useRef(false)
  const config = draft??data?.config
  const zone = state.settings.zone||''
  const running = !!data?.running
  const disabled = busy||running
  const block = loginOpen?'Закройте окно входа в MAX и заново проверьте настройки.':
    reading?'Не удалось проверить настройки. Обновите журнал и повторите предпросмотр.':
    review&&(review.version!==state.version||review.revision!==data?.revision)?
      'Данные изменились. Закройте окно и откройте предпросмотр заново.':''
  useEffect(()=>{
    if(busy)return
    let alive = true
    let timer:number|undefined
    async function read(){
      try{
        const status = await call<StartupStatus>({op:'max_auto_status'})
        if(!alive||active.current)return
        problem('')
        setData(status)
        if(status.running)timer = window.setTimeout(read,1800)
      }catch(e){
        if(alive&&!active.current)problem((e as Error).message)
      }
    }
    void read()
    return ()=>{alive=false;window.clearTimeout(timer)}
  },[state,saved,loginOpen,busy,refresh])

  function close(){
    if(active.current)return
    show(undefined)
    inspect(undefined)
    fail('')
  }
  async function run(command:StartupRequest){
    if(active.current||!data)return
    active.current=true
    lock(true)
    fail('')
    notify('')
    try{
      if(command.op==='max_auto_preview'){
        const snapshot = await call<StartupPreview>(command)
        show({snapshot,config:command.config,version:state.version,revision:data.revision})
        return
      }
      const result = await call<StartupStatus>(command)
      setData(result)
      show(undefined)
      inspect(undefined)
      if(command.op==='max_auto_disable'||command.op==='max_auto_save')setDraft(undefined)
      notify(command.op==='max_auto_disable'?'Автоотправка отключена.':
        command.op==='max_auto_stop'?'Запрошена остановка текущей рассылки. Уже начатую отправку проверьте в журнале.':
        command.op==='max_auto_resolve'?(command.action==='retry'?'Повтор разрешён для следующего подходящего запуска.':'Сверка сохранена. Повтора не будет.'):
        'Согласие сохранено. Первый проход по этим настройкам состоится при следующем запуске.')
      window.dispatchEvent(new Event('trackerchange'))
    }catch(e){fail((e as Error).message)}
    finally{active.current=false;lock(false)}
  }
  function change(patch:Partial<StartupConfig>){
    if(config)setDraft({...config,...patch})
    fail('')
    notify('')
  }
  return <section className="panel max-startup" aria-label="Автоотправка при запуске" id="max-startup" tabIndex={-1}>
    <header className="ma-split">
      <h2><CalendarDays size={20} aria-hidden/>Автоотправка при запуске</h2>
      <div className="actions">
        {data&&<span className="status" role="status">{running?'Идёт рассылка':data.consent?'Согласие сохранено':data.revision?'Нужно подтверждение':'Выключена'}</span>}
        {running&&<button className="btn danger" disabled={busy} onClick={()=>run({op:'max_auto_stop'})}>
          <Square aria-hidden/>Остановить рассылку</button>}
        {data&&(data.consent||data.revision)&&<button className="btn" disabled={busy} onClick={()=>run({op:'max_auto_disable'})}>
          Отключить автоотправку</button>}
        <button className="icon" aria-label="Обновить журнал MAX" disabled={busy} onClick={()=>check(n=>n+1)}>
          <RefreshCw size={17}/></button>
      </div>
    </header>
    {reading&&<p role="alert" className="error">{reading}</p>}
    {!data&&!reading&&<p role="status">Читаем настройки MAX…</p>}
    {data&&config&&<>
      <p>Время отправки определяется запуском приложения. Отдельного таймера для MAX нет.
        Вход в MAX, сохранение настроек и выход из сна рассылку не запускают.
        На паузе и в тихие часы проход пропускается до следующего запуска.</p>
      <small>Часовой пояс · {zone||'Системный'}　Тихие часы · {state.settings.quiet_start||'22:00'}–{state.settings.quiet_end||'08:00'}</small>
      {data.reason&&<p className="notice" role="status">{data.reason}</p>}
      {!data.work&&!data.reason&&<p className="notice">В этом профиле доступен только предпросмотр. Для автоотправки нужен рабочий профиль.</p>}
      {!data.saved&&data.work&&!data.reason&&<p className="notice">Сохраните вход в MAX, чтобы включить автоотправку.</p>}
      {notice&&<p className="ma-ok" role="status">{notice}</p>}
      {error&&!review&&!attempt&&<p className="error" role="alert">{error}</p>}
      <Journal status={data} zone={zone} busy={disabled} inspect={row=>{fail('');inspect(row)}}/>
      <Options state={state} config={config} open={open} disabled={disabled} change={change}/>
      <div className="ma-split ma-bottom">
        <span><ShieldCheck size={17} aria-hidden/>{draft?'Изменения ещё не сохранены':'Локальный просмотр без открытия MAX'}</span>
        <div className="actions">
          {draft&&<button className="link" disabled={disabled} onClick={()=>{setDraft(undefined);fail('')}}>Сбросить изменения</button>}
          <button className="primary" disabled={disabled||!!reading} onClick={()=>run({op:'max_auto_preview',config})}>
            <Eye aria-hidden/>Что будет отправлено</button>
        </div>
      </div>
      {review&&<ReviewDialog review={review} block={block} state={state} busy={busy} error={error} close={close}
        save={()=>{if(!block)void run({op:'max_auto_save',config:review.config,token:review.snapshot.token,confirmed:true})}}/>}
      {attempt&&<ResolveDialog attempt={attempt} zone={zone} busy={busy} error={error} close={close}
        resolve={action=>run({op:'max_auto_resolve',id:attempt.id,action,confirmed:true})}/>}
    </>}
  </section>
}
