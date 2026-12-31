import {RotateCcw,Trash2} from 'lucide-react'
import {type Preview,type State} from './types'
import {Empty} from './ui'

const names:Record<string,string>={projects:'Проект',stages:'Фаза',tasks:'Задача'}
export function Trash({state,preview}:{state:State,preview:Preview}){
 return <section className="panel">
  <div className="panel-head"><div><h2>Корзина · {state.trash.length}</h2><small>Удалённые объекты не участвуют в планах и напоминаниях. При восстановлении связи проверяются заново.</small></div>
   <button className="btn danger" disabled={!state.trash.length}
    onClick={()=>preview({kind:'empty_trash',version:state.version})}><Trash2/>Очистить корзину</button>
  </div>
  {state.trash.map(row=><div className="list-row" key={row.table+row.id}>
   <div className="grow"><small>{names[row.table]} · {new Date(row.stamp).toLocaleString('ru')}{row.project_title&&row.table!=='projects'?' · '+row.project_title:''}</small>
   <b>{row.title}</b><small>Фаз · {row.stages}　Задач · {row.tasks}　Связей · {row.edges}</small>
   {row.blocked&&<small className="danger">{row.blocked}</small>}</div>
   <button className="btn" disabled={!!row.blocked} onClick={()=>preview({kind:'restore',id:row.id,table:row.table,version:state.version})}><RotateCcw/>Восстановить</button>
  </div>)}
  {!state.trash.length&&<Empty title="Корзина пуста"/>}
 </section>
}
