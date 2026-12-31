import {useEffect, useRef, useState} from 'react'
import {CalendarDays, ExternalLink} from 'lucide-react'
import {call, type State} from './types'

type Choice = {id:string, name:string}
export type SyncState = {
  auto?:boolean, running?:boolean, lastSync?:string|null, syncError?:string|null, conflicts?:number
}
type Account = SyncState & {supported:boolean, connected:boolean, calendar:string, skipped:number, unreadable?:boolean}
type Operation = 'status'|'help'|'discover'|'connect'|'cancel'|'disconnect'|'enable_auto'|'disable_auto'

export function syncStatus(state:SyncState){
  if(state.running)return 'Идёт обмен с Яндексом…'
  if(!state.lastSync)return state.syncError?'Обмен не завершён':'Ожидание первой синхронизации'
  return 'Последний обмен · '+new Date(state.lastSync).toLocaleString('ru',{
    day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'
  })
}

function AutoScope(){
  return <p id="yandex-auto-scope">
    При автосинхронизации открытое приложение раз в минуту и после изменений передаёт в выбранный календарь
    названия, сроки и отметки связи всех активных задач со сроком за любые месяцы.
    Перенос связанного события в Яндексе меняет срок задачи и пересчитывает зависимые работы.
    Первоначальный план сохраняется. Подтверждение потребуется только при конфликте.
  </p>
}

// Keep the app password out of React state, form history and user-visible errors.
function discover(login:string,input:HTMLInputElement){
  const password = input.value
  input.value = ''
  return call<{choices:Choice[]}>({op:'yandex_discover',login,password})
}

export function YandexSettings({state}:{state:State}){
  const month = state.today.slice(0,7)
  const user = useRef<HTMLInputElement>(null)
  const secret = useRef<HTMLInputElement>(null)
  const request = useRef(0)
  const temporary = useRef(false)
  const [data,setData] = useState<Account|null>(null)
  const [choices,setChoices] = useState<Choice[]|null>(null)
  const [selected,select] = useState('')
  const [auto,setAuto] = useState(true)
  const [busy,setBusy] = useState<Operation|null>('status')
  const [error,setError] = useState('')
  const [hint,setHint] = useState('')
  const disabled = busy!==null
  const connected = data?.connected

  async function run(op:Operation){
    const id = ++request.current
    const active = ()=>id===request.current
    setBusy(op)
    setError('')
    setHint('')
    try {
      if(op==='help'){
        const result = await call<{opened:boolean}>({op:'yandex_help'})
        if(active())setHint(result.opened?'В Яндекс ID создайте пароль типа «Календарь».':
          'Откройте настройки паролей приложений в Яндекс ID.')
        return
      }
      if(op==='discover'){
        const login = user.current?.value.trim()
        const input = secret.current
        if(!login || !input?.value.trim()){
          if(input)input.value=''
          setError('Укажите логин Яндекс ID и пароль приложения типа «Календарь».')
          if(!login)user.current?.focus()
          else input?.focus()
          return
        }
        temporary.current = true
        const result = await discover(login,input)
        if(!active())return
        select('')
        setAuto(true)
        setChoices(result.choices)
        if(!result.choices.length)setError('Нет доступных календарей. Проверьте права в Яндексе.')
        return
      }
      if(op==='cancel'){
        await call({op:'yandex_cancel'})
        if(!active())return
        temporary.current = false
        select('')
        setChoices(null)
        return
      }
      if(op==='connect' && !choices?.some(c=>c.id===selected))return
      const result = op==='connect'
        ?await call<Account>({op:auto?'yandex_connect_auto':'yandex_connect',id:selected,month})
        :await call<Account>({op:'yandex',action:op,month})
      if(!active())return
      setData(result)
      temporary.current = false
      select('')
      setChoices(null)
    } catch {
      if(!active())return
      if(op==='discover'||op==='connect'){
        try {
          await call({op:'yandex_cancel'})
          if(active())temporary.current=false
        } catch { /* Retry cleanup on leaving settings. */ }
        if(active()){
          setChoices(null)
          select('')
          setError(op==='discover'
            ?'Не удалось получить календари. Проверьте логин, пароль приложения и соединение. По данным Яндекса новый пароль может начать действовать через 2–3 часа.'
            :'Не удалось подключить календарь. Войдите заново и выберите календарь в течение пяти минут.')
        }
      }else if(op==='help'){
        setError('Не удалось открыть Яндекс ID. Откройте раздел «Пароли приложений» в своём аккаунте.')
      }else if(op==='cancel'){
        setError('Не удалось завершить временный вход. Повторите отмену.')
      }else if(op==='enable_auto'||op==='disable_auto'){
        setError('Не удалось изменить режим обмена. Проверьте настройки и повторите попытку.')
      }else{
        setError('Не удалось проверить сохранённые настройки Яндекса. Повторите попытку.')
      }
    } finally {
      if(active())setBusy(null)
    }
  }
  useEffect(()=>{
    void run('status')
    return ()=>{
      request.current++
      if(temporary.current)void call({op:'yandex_cancel'}).catch(()=>{})
    }
  },[])
  useEffect(()=>{
    if(!connected || !data?.auto || disabled)return
    let active = true
    let checking = false
    const unavailable = 'Не удалось проверить состояние синхронизации.'
    const readStatus = async()=>{
      if(checking)return
      checking = true
      try{
        const status = await call<Account>({op:'yandex',action:'status',month})
        if(active){
          setData(status)
          setError(previous=>previous===unavailable?'':previous)
        }
      }catch{
        if(active)setError(unavailable)
      }finally{
        checking = false
      }
    }
    const firstCycle = !data.lastSync && !data.syncError
    const timer = window.setInterval(readStatus,data.running||firstCycle?3000:60000)
    return ()=>{active=false;window.clearInterval(timer)}
  },[connected,data,disabled,month])

  const status = busy==='status'?'Проверка настроек…':busy==='discover'?'Получаем список календарей…':
    busy==='connect'?'Подключение календаря…':busy==='disconnect'?'Отключение…':busy==='cancel'?'Отмена…':
    data?.unreadable?'Данные входа недоступны':connected?'Вход сохранён':choices?'Выберите один календарь в течение пяти минут':'Встречи и двусторонняя сверка сроков'
  return <section className="panel cal-yandex" id="yandex-settings" aria-label="Яндекс Календарь">
    <div className="cal-source-intro">
      <CalendarDays size={23} aria-hidden/>
      <div>
        <h2>Яндекс Календарь</h2>
        <span role="status">{status}</span>
      </div>
    </div>
    {error && <p role="alert">{error}</p>}
    {!data && error && <button className="btn" disabled={disabled} onClick={()=>run('status')}>Проверить настройки</button>}
    {data && (!data.supported?<p>На этом устройстве недоступно защищённое хранение данных входа.</p>:data.unreadable?<div>
      <p role="alert">Не удалось прочитать данные входа. Проверьте доступ к системному хранилищу и повторите попытку.
        При необходимости отключите календарь на этом устройстве и войдите заново. Встречи останутся в Яндексе.</p>
      <button className="btn" disabled={disabled} onClick={()=>run('status')}>Проверить настройки</button>
      <button className="btn" disabled={disabled} onClick={()=>run('disconnect')}>Отключить на этом устройстве</button>
    </div>:connected?<div>
      <h3>{data.calendar}</h3>
      <div className="cal-yandex-sync">
        <div>
          <strong>{data.auto?'Автосинхронизация включена':'Ручная синхронизация'}</strong>
          {data.auto && <p role="status">{syncStatus(data)}</p>}
          {data.auto && !!data.conflicts &&
            <p>Конфликтов — {data.conflicts}. Откройте «Календарь» и нажмите «Разобрать конфликты».</p>}
          {data.auto && data.syncError && <p role="alert">{data.syncError}</p>}
          {!data.auto && <p>Сейчас каждое изменение нужно подтвердить через «Календарь» → «Сверить сроки Яндекса».</p>}
        </div>
        <AutoScope/>
        <button className={data.auto?'btn':'primary'} disabled={disabled} aria-describedby="yandex-auto-scope"
          onClick={()=>run(data.auto?'disable_auto':'enable_auto')}>
          {data.auto?'Отключить автосинхронизацию':'Включить автосинхронизацию'}
        </button>
      </div>
      <p>Чтобы сменить календарь, отключите его и войдите снова. События в Яндексе сохранятся.
        Отозвать пароль приложения можно в Яндекс ID.</p>
      <button className="btn" disabled={disabled} onClick={()=>run('disconnect')}>Отключить на этом устройстве</button>
    </div>:choices?<div className="cal-yandex-fields">
      <label>Календарь Яндекса
        <select value={selected} disabled={disabled} onChange={e=>select(e.target.value)}>
          <option value="" disabled>Выберите календарь</option>
          {choices.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
      </label>
      <p>Из этого календаря будут загружаться встречи. Учитывайте, кому ещё открыт доступ к календарю.</p>
      <div className="cal-yandex-sync">
        <label className="cal-yandex-choice">
          <input type="checkbox" checked={auto} disabled={disabled} aria-describedby="yandex-auto-scope"
            onChange={event=>setAuto(event.target.checked)}/>
          Автоматическая синхронизация
        </label>
        {auto?<AutoScope/>:<p id="yandex-auto-scope">Ручной режим. Для отправки названия, срока и отметок связи
          или принятия новой даты нужно будет подтвердить каждое изменение в календаре.</p>}
      </div>
      <div className="cal-source-row">
        <button className="btn" disabled={disabled} onClick={()=>run('cancel')}>Отмена</button>
        <button className="primary" disabled={disabled||!selected} onClick={()=>run('connect')}>Подключить календарь</button>
      </div>
    </div>:<div className="cal-yandex-fields">
      <p id="yandex-credentials">Создайте в Яндекс ID отдельный пароль приложения типа «Календарь».
        Пароль самого аккаунта сюда не вводите.</p>
      <button className="btn" disabled={disabled} onClick={()=>run('help')}>
        <ExternalLink aria-hidden/>Создать пароль приложения
      </button>
      {hint && <p role="status">{hint}</p>}
      <div className="cal-yandex-pair">
        <label>Логин Яндекс ID
          <input ref={user} autoComplete="off" autoCapitalize="none" spellCheck={false} disabled={disabled}
            placeholder="Логин или полный адрес почты"/>
        </label>
        <label>Пароль приложения
          <input ref={secret} type="password" autoComplete="off" autoCapitalize="none" spellCheck={false}
            disabled={disabled} aria-describedby="yandex-credentials" onKeyDown={e=>{
              if(e.key==='Enter'&&!e.nativeEvent.isComposing&&!disabled){
                e.preventDefault()
                void run('discover')
              }
            }}/>
        </label>
      </div>
      <p>После входа выберите календарь для синхронизации. Данные входа защищает операционная система.</p>
      <button className="primary" disabled={disabled} onClick={()=>run('discover')}>Найти календари</button>
    </div>)}
  </section>
}
