// Archived settings view. This module has no bridge or account access and is not imported by the app.
import {CalendarClock, FileJson} from 'lucide-react'
import type {State} from './types'

type AccountAction = 'status'|'connect'|'disconnect'|'install'
type Props = {
  state:State, data:{supported:boolean,configured?:boolean,connected:boolean}|null,
  busy:AccountAction|null, error:string, account:(action:AccountAction)=>void
}

export function GoogleSettings({state,data,busy,error,account}:Props){
  const ready = data?.configured
  const connected = data?.connected
  const disabled = busy!==null
  const status = busy==='connect'?'Завершите вход в системном браузере в течение пяти минут.':
    busy==='install'?'Выбор файла…':busy==='disconnect'?'Отключение…':busy==='status'?'Проверка настроек…':
    connected?'Вход сохранён':ready?'Приложение настроено. Выберите аккаунт Google.':
    'Встречи рядом с задачами и перенос сроков в обе стороны.'
  return <section id="google-settings" className="cal-google panel" tabIndex={-1} aria-label="Google Календарь">
    <div className="cal-google-intro">
      <CalendarClock size={23} aria-hidden/>
      <div>
        <h2>Google Календарь</h2>
        <span role="status">{status}</span>
      </div>
    </div>
    {error && <div className="cal-google-row">
      <p role="alert">{error}</p>
      <button className="btn" disabled={disabled} onClick={()=>account('status')}>Проверить настройки</button>
    </div>}
    {data?.supported===false?<p>Для безопасного хранения доступа требуется Windows.</p>:connected?<div>
      {!ready && <p role="alert">Настройки Google недоступны. Отключите календарь и выберите JSON заново.</p>}
      <p>Откройте «Календарь» для просмотра встреч в часовом поясе {state.settings.zone||'компьютера'}.
        Нажмите «Сверить сроки», чтобы отправить задачу или принять перенос из Google.</p>
      <p>Отключение удаляет локальный ключ доступа. События остаются в Google.
        Полностью отозвать разрешение можно в настройках аккаунта Google.</p>
      <button className="btn" disabled={disabled} onClick={()=>account('disconnect')}>Отключить на этом устройстве</button>
    </div>:data && <div className="cal-google-login">
      {!ready && <>
        <h3>Однократная настройка приложения</h3>
        <p>Для входа Project Tracker нужно один раз зарегистрировать в Google Cloud.
          Выберите JSON настольного OAuth-клиента. Настройки сохранятся в этом профиле Windows.</p>
        <details>
          <summary>Где взять файл Google?</summary>
          <p>Запросите файл у администратора приложения или зарегистрируйте приложение в своём проекте
            Google Cloud. Включите Google Calendar API, настройте экран согласия, создайте OAuth-клиент
            типа «Настольное приложение» и скачайте JSON.</p>
        </details>
      </>}
      {ready && <p>В системном браузере выберите аккаунт и подтвердите доступ к календарю.
        Если Google попросит пароль или код подтверждения, вводите их только на странице Google.</p>}
      <div className="cal-google-row">
        {!ready && <button className="primary" disabled={disabled} onClick={()=>account('install')}>
          <FileJson aria-hidden/>Выбрать файл Google
        </button>}
        <button className={ready?'primary':'btn'} disabled={disabled||!ready} onClick={()=>account('connect')}>
          Войти через Google
        </button>
      </div>
      <p>Google запросит чтение и изменение событий во всех календарях, которыми вы владеете.
        Project Tracker загружает встречи основного календаря при открытии, смене месяца и изменении задач.
        Для отправки названия, срока и отметок связи нужно отдельное подтверждение.</p>
    </div>}
  </section>
}
